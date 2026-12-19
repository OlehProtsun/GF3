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
