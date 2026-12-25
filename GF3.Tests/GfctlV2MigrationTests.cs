using DataAccessLayer.Models.DataBaseContext;
using Microsoft.Data.Sqlite;
using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Infrastructure;
using Microsoft.EntityFrameworkCore.Migrations;
using System.Security.Cryptography;
using System.Text.Json;
using WebApi.Infrastructure;

namespace GF3.Tests;

public sealed class GfctlV2MigrationTests
{
    [Theory]
    [InlineData(null, false)]
    [InlineData("v1", false)]
    [InlineData("v2", true)]
    public void NormalStartupIsOptIn(string? mode, bool expected) =>
        Assert.Equal(expected, GfctlV2Startup.Enabled(mode));

    [Theory]
    [InlineData("")]
    [InlineData("unknown")]
    [InlineData("V2")]
    public void UnknownGenerationNeverFallsBackToV1(string generation) =>
        Assert.Throws<InvalidOperationException>(() => GfctlV2Startup.Enabled(generation));

    [Theory]
    [InlineData(null, "v2", "GENERATION_MISMATCH")]
    [InlineData("v1", "v2", "GENERATION_MISMATCH")]
    [InlineData("v2", null, "ENROLLMENT_MISSING")]
    [InlineData("v3", null, "GENERATION_UNKNOWN")]
    public void ProductionEnrollmentIsIndependentOfTheGenerationSelector(string? mode, string? enrolled, string reason)
    {
        Assert.Equal(reason, Assert.Throws<InvalidOperationException>(() =>
            GfctlV2Startup.Enabled(mode, enrolled, true)).Data["gfctlStartupReason"]);
        Assert.False(GfctlV2Startup.Enabled(null, null, true));
        Assert.False(GfctlV2Startup.Enabled("v1", null, true));
        Assert.True(GfctlV2Startup.Enabled("v2", "v2", true));
    }

    [Fact]
    public void UnreadableOrInvalidEnrollmentDoesNotBecomeLegacy()
    {
        using var temp = new EnrollmentFixture();
        Assert.Null(GfctlV2Startup.ReadEnrollment(temp.Path));
        File.WriteAllText(temp.Path,"v2\n");
        Assert.Equal("v2",GfctlV2Startup.ReadEnrollment(temp.Path));
        File.WriteAllText(temp.Path,"v1\n");
        Assert.Equal("ENROLLMENT_INVALID",Assert.Throws<InvalidOperationException>(() =>
            GfctlV2Startup.ReadEnrollment(temp.Path)).Data["gfctlStartupReason"]);
    }

    [Fact]
    public void VolumeIdentityIsIndependentOfMatchingSchema()
    {
        using var expected=new EnrollmentFixture();
        using var mounted=new EnrollmentFixture();
        static string Reason(Action action)=>(string)Assert.Throws<InvalidOperationException>(action).Data["gfctlStartupReason"]!;
        Assert.Equal("VOLUME_EXPECTATION_MISSING",Reason(()=>GfctlV2Startup.CheckVolume(expected.Path,mounted.Path)));
        File.WriteAllText(expected.Path,new string('a',32));
        Assert.Equal("VOLUME_UNKNOWN",Reason(()=>GfctlV2Startup.CheckVolume(expected.Path,mounted.Path)));
        File.WriteAllText(mounted.Path,new string('b',32));
        Assert.Equal("VOLUME_MISMATCH",Reason(()=>GfctlV2Startup.CheckVolume(expected.Path,mounted.Path)));
        File.WriteAllText(mounted.Path,new string('a',32)+"\n");
        GfctlV2Startup.CheckVolume(expected.Path,mounted.Path);
    }

    private sealed class EnrollmentFixture : IDisposable
    {
        private readonly DirectoryInfo dir=Directory.CreateTempSubdirectory("gfctl-v2-generation-");
        public string Path => System.IO.Path.Combine(dir.FullName,"enrolled-generation");
        public void Dispose() => dir.Delete(true);
    }

    [Fact]
    public void UnknownFlagOrRestoreWithoutV2CannotFallThroughToLegacyMigrate()
    {
        Assert.Throws<InvalidOperationException>(() => GfctlV2Startup.CheckArguments(true, ["--other"], false));
        Assert.Throws<InvalidOperationException>(() => GfctlV2Startup.CheckArguments(false, ["--gfctl-v2-verify-restore"], false));
        Assert.Throws<InvalidOperationException>(() => GfctlV2Startup.CheckArguments(false, ["--gf3-maintenance-migrat"], false));
        GfctlV2Startup.CheckArguments(true, ["--gf3-maintenance-health"], false);
        GfctlV2Startup.CheckArguments(false, ["--gf3-maintenance-migrate"], false);
    }

    [Fact]
    public async Task ReadOnlyVerificationUsesWalAndRefusesSchemaHistoryAndLockDriftWithoutRepairs()
    {
        var dir = Directory.CreateTempSubdirectory("gfctl-v2-readiness-");
        try
        {
            var path = Path.Combine(dir.FullName, "synthetic.sqlite");
            var connectionString = $"Data Source={path};Pooling=False";
            await using var db = new AppDbContext(new DbContextOptionsBuilder<AppDbContext>().UseSqlite(connectionString).Options);
            Assert.Equal("DATABASE_MISSING", (await Assert.ThrowsAsync<InvalidOperationException>(() => GfctlV2Startup.VerifyAsync(db, path, new string('a',64)))).Data["gfctlStartupReason"]);
            Assert.False(File.Exists(path));
            await db.Database.MigrateAsync();
            await using var writer = new SqliteConnection(connectionString);
            await writer.OpenAsync();
            async Task Sql(string sql) { await using var q = writer.CreateCommand(); q.CommandText = sql; await q.ExecuteNonQueryAsync(); }
            await Sql("PRAGMA journal_mode=WAL; PRAGMA wal_autocheckpoint=0; CREATE TABLE readiness_fixture(id INTEGER PRIMARY KEY);");
            var expected = await GfctlV2Startup.CatalogDigestAsync(writer);
            var ids = db.Database.GetMigrations().ToArray();
            await GfctlV2Startup.VerifyAsync(db,path,expected);
            await GfctlV2Startup.VerifyAsync(db,path,expected,GfctlV2Startup.HistoryDigest(ids));
            await Assert.ThrowsAsync<InvalidOperationException>(() => GfctlV2Startup.VerifyAsync(db,path,expected,new string('d',64)));
            async Task Refusal(string reason, string schema)
            {
                var error = await Assert.ThrowsAsync<InvalidOperationException>(() => GfctlV2Startup.VerifyAsync(db,path,schema));
                Assert.Equal(reason,error.Data["gfctlStartupReason"]);
            }
            await Refusal("SCHEMA_MISMATCH",new string('0',64));
            await Sql("CREATE INDEX fixture_index ON readiness_fixture(id);");
            await Refusal("SCHEMA_MISMATCH",expected);
            await Sql("DROP INDEX fixture_index; INSERT INTO __EFMigrationsLock(Id,Timestamp) VALUES(1,'2026-01-01');");
            await Refusal("LOCK_HELD",expected);
            await Sql("DELETE FROM __EFMigrationsLock; INSERT INTO __EFMigrationsHistory VALUES('99999999999999_New','10.0.9');");
            await Refusal("HISTORY_NEWER",expected);
            await Sql("DELETE FROM __EFMigrationsHistory WHERE MigrationId='99999999999999_New';");
            await Sql("DELETE FROM __EFMigrationsHistory WHERE MigrationId=(SELECT max(MigrationId) FROM __EFMigrationsHistory);");
            await Refusal("MIGRATIONS_PENDING",expected);
            Assert.Equal(ids.Length - 1, (await db.Database.GetAppliedMigrationsAsync()).Count());
        }
        finally { dir.Delete(recursive: true); }
    }

    [Theory]
    [InlineData("WAL")]
    [InlineData("DELETE")]
    public async Task OnlyPrivateHealthCanReadASidecarFreeCheckpoint(string mode)
    {
        var dir = Directory.CreateTempSubdirectory("gfctl-v2-checkpoint-");
        try
        {
            var path = Path.Combine(dir.FullName, "SQLite.db");
            var connection = new SqliteConnectionStringBuilder { DataSource = path, Pooling = false }.ToString();
            await using var model = new AppDbContext(new DbContextOptionsBuilder<AppDbContext>().UseSqlite(connection).Options);
            await model.Database.MigrateAsync();
            string expected;
            await using (var writer = new SqliteConnection(connection))
            {
                await writer.OpenAsync();
                async Task Sql(string sql) { await using var q = writer.CreateCommand(); q.CommandText = sql; await q.ExecuteNonQueryAsync(); }
                await Sql("PRAGMA journal_mode=" + mode + "; PRAGMA wal_autocheckpoint=0;");
                var previous = await GfctlV2Startup.CatalogDigestAsync(writer);
                await Sql("CREATE TABLE committed_witness(id INTEGER); INSERT INTO committed_witness VALUES(7);");
                expected = await GfctlV2Startup.CatalogDigestAsync(writer);
                Assert.NotEqual(previous, expected);
                if (mode == "WAL")
                {
                    Assert.True(new FileInfo(path + "-wal").Length > 0);
                    var refused = await Assert.ThrowsAsync<InvalidOperationException>(() =>
                        GfctlV2Startup.VerifyFencedHealthFileAsync(model, path, previous));
                    Assert.Equal("CHECKPOINT_UNPROVEN", refused.Data["gfctlStartupReason"]);
                    await GfctlV2Startup.VerifyAsync(model, path, expected); // genuinely sees WAL, not the stale main
                    await Sql("PRAGMA wal_checkpoint(TRUNCATE);");
                }
            }
            Assert.Empty(dir.EnumerateFiles("SQLite.db-*"));
            var main = await File.ReadAllBytesAsync(path);
            Assert.Equal(mode == "WAL" ? (byte)2 : (byte)1, main[18]); Assert.Equal(main[18], main[19]);
            await GfctlV2Startup.VerifyFencedHealthFileAsync(model, path, expected);
            var drift = await Assert.ThrowsAsync<InvalidOperationException>(() =>
                GfctlV2Startup.VerifyFencedHealthFileAsync(model, path, new string('0',64)));
            Assert.Equal("SCHEMA_MISMATCH", drift.Data["gfctlStartupReason"]);
            // EF first initializes each fresh model at GetMigrations inside the real checker.
            // A sidecar, a metadata-only change, or a size change must each invalidate the receipt.
            async Task Interleave(Action change, Action restore)
            {
                var changed = false;
                await using var interleaved = new AppDbContext(new DbContextOptionsBuilder<AppDbContext>().UseSqlite(connection)
                    .LogTo(_ => { changed = true; change(); },
                        [Microsoft.EntityFrameworkCore.Diagnostics.CoreEventId.ContextInitialized]).Options);
                Assert.False(changed);
                try
                {
                    var raced = await Assert.ThrowsAsync<InvalidOperationException>(() =>
                        GfctlV2Startup.VerifyFencedHealthFileAsync(interleaved, path, expected));
                    Assert.True(changed); Assert.Equal("CHECKPOINT_UNPROVEN", raced.Data["gfctlStartupReason"]);
                }
                finally { if (changed) restore(); } // only this test's private synthetic fixture
            }
            await Interleave(() => File.WriteAllBytes(path + "-shm", []), () => File.Delete(path + "-shm"));
            var oldWrite = File.GetLastWriteTimeUtc(path);
            await Interleave(() => File.SetLastWriteTimeUtc(path, oldWrite.AddMinutes(-2)),
                () => File.SetLastWriteTimeUtc(path, oldWrite));
            void Size(long length)
            {
                using (var stream = new FileStream(path, FileMode.Open, FileAccess.Write, FileShare.ReadWrite | FileShare.Delete))
                    stream.SetLength(length);
                File.SetLastWriteTimeUtc(path, oldWrite); // isolate the size comparison from the timestamp comparison
            }
            await Interleave(() => Size(main.LongLength + 1), () => Size(main.LongLength));
            Assert.Equal(main, await File.ReadAllBytesAsync(path));
            Assert.Empty(dir.EnumerateFiles("SQLite.db-*"));
        }
        finally { dir.Delete(recursive: true); }
    }

    [Fact]
    public void PrivateHealthRequiresKernelReadOnlyDataMountAndNoOverrides()
    {
        const string root = "42 10 8:1 / / rw,relatime - ext4 /dev/example rw";
        const string data = "43 42 8:1 /fixture /data ro,relatime - ext4 /dev/example rw";
        Assert.Equal(43, GfctlV2Startup.FencedDataMountId([root, data]));
        Assert.Null(GfctlV2Startup.FencedDataMountId([]));
        Assert.Null(GfctlV2Startup.FencedDataMountId([root]));
        Assert.Null(GfctlV2Startup.FencedDataMountId([root, data.Replace("ro,relatime","rw,relatime")]));
        Assert.Null(GfctlV2Startup.FencedDataMountId([root, data.Replace("ro,relatime","ro,rw")]));
        Assert.Null(GfctlV2Startup.FencedDataMountId([root, data, data]));
        Assert.Null(GfctlV2Startup.FencedDataMountId([root, data, data.Replace("/data ", "/data/SQLite.db ")]));
        Assert.Null(GfctlV2Startup.FencedDataMountId([root, data, "not mountinfo"]));
        Assert.Null(GfctlV2Startup.FencedDataMountId([root, data.Replace(" - ext4", " ext4")]));
    }

    [Fact]
    public void PrivateCheckpointRejectsEveryAmbiguousSidecarAndDeniedObservation()
    {
        var dir = Directory.CreateTempSubdirectory("gfctl-v2-checkpoint-shape-");
        try
        {
            var path = Path.Combine(dir.FullName, "SQLite.db");
            using (var c = new SqliteConnection(new SqliteConnectionStringBuilder { DataSource=path, Pooling=false }.ToString()))
            {
                c.Open(); using var q=c.CreateCommand(); q.CommandText="CREATE TABLE witness(id INTEGER);"; q.ExecuteNonQuery();
            }
            var basis = GfctlV2Startup.FencedHealthBasis(path);
            void Refused() => Assert.Equal("CHECKPOINT_UNPROVEN", Assert.Throws<InvalidOperationException>(() =>
                GfctlV2Startup.FencedHealthBasis(path)).Data["gfctlStartupReason"]);
            foreach (var suffix in new[] { "-wal", "-shm", "-journal" })
            {
                var sidecar = path + suffix;
                File.WriteAllBytes(sidecar, []); Refused();
                File.WriteAllBytes(sidecar, [7]); Refused(); File.Delete(sidecar);
                Directory.CreateDirectory(sidecar); Refused(); Directory.Delete(sidecar);
                if (OperatingSystem.IsLinux())
                {
                    File.CreateSymbolicLink(sidecar, Path.Combine(dir.FullName,"deliberately-absent"));
                    try { Refused(); } finally { File.Delete(sidecar); }
                }
            }
            if (OperatingSystem.IsLinux() && Environment.UserName != "root")
            {
                var old = File.GetUnixFileMode(dir.FullName);
                try { File.SetUnixFileMode(dir.FullName, UnixFileMode.None); Refused(); }
                finally { File.SetUnixFileMode(dir.FullName, old); }
            }
            Assert.Equal(basis, GfctlV2Startup.FencedHealthBasis(path));
        }
        finally { dir.Delete(recursive:true); }
    }

    [Fact]
    public async Task PrivateRestoreEntryPointReadsSyntheticCopyWithoutHostOrDatabaseWrites()
    {
        var dir = Directory.CreateDirectory(Path.Combine(Path.GetTempPath(), "gfctl-v2-restore-" + Guid.NewGuid().ToString("N")));
        try
        {
            var database = Path.Combine(dir.FullName, "SQLite.db");
            var connectionString = $"Data Source={database};Pooling=False";
            await using (var app = new AppDbContext(new DbContextOptionsBuilder<AppDbContext>().UseSqlite(connectionString).Options))
                await app.Database.MigrateAsync();
            string expected;
            await using (var c = new SqliteConnection(connectionString))
            {
                await c.OpenAsync();
                expected = await GfctlV2Startup.CatalogDigestAsync(c);
            }
            var hash = Convert.ToHexString(SHA256.HashData(await File.ReadAllBytesAsync(database)));
            async Task<(int Exit,string Output)> Run(string environment, string path, string digest)
            {
                var info = new System.Diagnostics.ProcessStartInfo("dotnet")
                { UseShellExecute=false, RedirectStandardOutput=true, RedirectStandardError=true, CreateNoWindow=true };
                info.ArgumentList.Add(typeof(GfctlV2Startup).Assembly.Location);
                info.ArgumentList.Add("--gfctl-v2-lab-verify-restore");
                info.ArgumentList.Add(path); info.ArgumentList.Add(digest);
                info.Environment["ASPNETCORE_ENVIRONMENT"] = info.Environment["DOTNET_ENVIRONMENT"] = environment;
                info.Environment.Remove("GF3_CONNECTION_STRING");
                using var process=System.Diagnostics.Process.Start(info)!;
                var stdout=process.StandardOutput.ReadToEndAsync();
                var stderr=process.StandardError.ReadToEndAsync();
                using var limit=new CancellationTokenSource(TimeSpan.FromSeconds(60));
                try { await process.WaitForExitAsync(limit.Token); }
                finally { if (!process.HasExited) process.Kill(entireProcessTree:true); }
                await stderr;
                return (process.ExitCode, await stdout);
            }
            var result=await Run("GfctlRestoreLab",dir.FullName,expected);
            Assert.Equal(0,result.Exit);
            using var json=JsonDocument.Parse(result.Output);
            Assert.True(json.RootElement.GetProperty("schemaVerified").GetBoolean());
            Assert.False(json.RootElement.GetProperty("workersStarted").GetBoolean());
            Assert.NotEqual(0,(await Run("Other",dir.FullName,expected)).Exit);
            Assert.NotEqual(0,(await Run("GfctlRestoreLab",dir.Parent!.FullName,expected)).Exit);
            Assert.NotEqual(0,(await Run("GfctlRestoreLab",dir.FullName,new string('d',64))).Exit);
            Assert.Equal(hash,Convert.ToHexString(SHA256.HashData(await File.ReadAllBytesAsync(database))));
        }
        finally { dir.Delete(recursive:true); }
    }

    [Fact]
    public void IsolatedInspectorReadsCompiledStandaloneOperationsAndRealProviderCommands()
    {
        using var db = new AppDbContext(new DbContextOptionsBuilder<AppDbContext>().UseSqlite("Data Source=:memory:").Options);
        var catalog = JsonSerializer.SerializeToElement(GfctlEfCatalog.Describe(db));
        Assert.Equal("Microsoft.EntityFrameworkCore.Sqlite", catalog.GetProperty("provider").GetString());
        Assert.False(catalog.GetProperty("hasRuntimeSeed").GetBoolean());
        var m = catalog.GetProperty("migrations").EnumerateArray().ToArray();
        Assert.Equal(db.Database.GetMigrations(), m.Select(x=>x.GetProperty("id").GetString()));
        var hero = m.Single(x => x.GetProperty("id").GetString() == "20261219160000_AddEmployeeHeroThemes");
        var create = hero.GetProperty("operations")[0];
        Assert.Equal("CreateTableOperation",create.GetProperty("kind").GetString());
        Assert.Equal("employee_account",create.GetProperty("ForeignKeys")[0].GetProperty("PrincipalTable").GetString());
        string sql = hero.GetProperty("commands")[0].GetProperty("text").GetString()!;
        Assert.Contains("ON DELETE CASCADE", sql);
        Assert.DoesNotContain("CHECK", sql);
        Assert.False(hero.GetProperty("commands")[0].GetProperty("suppressTransaction").GetBoolean());
    }
}
