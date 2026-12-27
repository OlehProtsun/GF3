using System.Buffers.Binary;
using System.Security.Cryptography;
using System.Text;
using DataAccessLayer.Models.DataBaseContext;
using Microsoft.Data.Sqlite;
using Microsoft.EntityFrameworkCore;

namespace WebApi.Infrastructure;

public static class GfctlV2Startup
{
    public const string CatalogVersion = "gfctl-sqlite-catalog-v1";
    public const string HistoryVersion = "gfctl-sqlite-history-v1";

    // Portable, no-listener verification for disposable restore drills. This path
    // never builds the web host, resolves app configuration, or starts hosted services.
    // The production maintenance flags retain their separate protected /data contract.
    public static async Task VerifyPrivateLabRestoreAsync(string dir, string expectedSchema)
    {
        if (Environment.GetEnvironmentVariable("DOTNET_ENVIRONMENT") != "GfctlRestoreLab" ||
            Environment.GetEnvironmentVariable("ASPNETCORE_ENVIRONMENT") != "GfctlRestoreLab" ||
            Environment.GetEnvironmentVariable("GF3_CONNECTION_STRING") is not null ||
            !Path.IsPathFullyQualified(dir))
            throw new InvalidOperationException("Private restore requires the explicit isolated lab environment.");
        var temp = Path.TrimEndingDirectorySeparator(Path.GetFullPath(Path.GetTempPath()));
        var child = new DirectoryInfo(Path.GetFullPath(dir));
        var comparison = OperatingSystem.IsWindows() ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal;
        const string prefix = "gfctl-v2-restore-";
        if (!child.Exists || !string.Equals(child.Parent?.FullName, temp, comparison) ||
            !child.Name.StartsWith(prefix, StringComparison.Ordinal) ||
            !Guid.TryParseExact(child.Name[prefix.Length..], "N", out _) ||
            (child.Attributes & FileAttributes.ReparsePoint) != 0)
            throw new InvalidOperationException("Restore directory must be a dedicated non-linked OS temporary directory.");
        string path = Path.Combine(child.FullName, "SQLite.db");
        foreach (var f in child.EnumerateFileSystemInfos("SQLite.db*"))
            if ((f.Attributes & (FileAttributes.Directory | FileAttributes.ReparsePoint)) != 0)
                throw new InvalidOperationException("Restore database and journal entries must be plain files.");
        await using var model = new AppDbContext(new DbContextOptionsBuilder<AppDbContext>().UseSqlite("Data Source=:memory:").Options);
        using var limit = new CancellationTokenSource(TimeSpan.FromMinutes(2));
        await VerifyAsync(model, path, RequiredDigest(expectedSchema, "expected restored schema"), ct: limit.Token);
        Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { status="ok", mode="private-restore-only",
            schemaVerified=true, historyVerified=true, workersStarted=false }));
    }

    public const string EnrollmentFile = "/run/gfctl/enrolled-generation";
    public const int RefusedExit = 78;

    // Machine-readable startup results must not depend on localized exception text,
    // a container's generic failure code or an unrelated initialization exception.
    public static InvalidOperationException Refuse(string code, string detail)
    {
        var e = new InvalidOperationException(detail);
        e.Data["gfctlStartupReason"] = code;
        return e;
    }

    // The operator binds this root-provisioned, read-only record independently of
    // the SQLite volume and of the application's normal environment configuration.
    // Enrollment never happens implicitly inside an application process.
    public static string? ReadEnrollment(string path)
    {
        try
        {
            var info = new FileInfo(path);
            var attributes = File.GetAttributes(path);
            if ((attributes & (FileAttributes.Directory | FileAttributes.ReparsePoint)) != 0 || info.Length is < 2 or > 5)
                throw Refuse("ENROLLMENT_INVALID", "Unexpected enrollment file.");
            var value = File.ReadAllText(path);
            if (value is not ("v2" or "v2\n")) throw Refuse("ENROLLMENT_INVALID", "Unknown enrollment record.");
            return "v2";
        }
        catch (FileNotFoundException) { return null; }
        catch (DirectoryNotFoundException) { return null; }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        { throw Refuse("ENROLLMENT_UNREADABLE", "Cannot read the independent enrollment record."); }
    }

    public const string EnrolledVolumeFile = "/run/gfctl/enrolled-volume";
    public const string VolumeMarkerFile = "/data/.gfctl-volume-id";

    // This supplements, not replaces, the supervisor's independent mount/volume
    // identity check. A retained release DB with the same schema is NOT by itself this target.
    public static void CheckVolume(string expectedFile, string actualFile)
    {
        static string ReadStamp(string path, string code)
        {
            try
            {
                var info = new FileInfo(path);
                if ((File.GetAttributes(path) & (FileAttributes.Directory | FileAttributes.ReparsePoint)) != 0 ||
                    info.Length is < 32 or > 33) throw Refuse(code, "Invalid volume identity record.");
                var stamp=File.ReadAllText(path);
                if (stamp.EndsWith('\n')) stamp=stamp[..^1];
                if (stamp.Length != 32 || !stamp.All(c => c is >= '0' and <= '9' or >= 'a' and <= 'f'))
                    throw Refuse(code, "Invalid volume identity record.");
                return stamp;
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
            { throw Refuse(code, "Required volume identity record is missing or unreadable."); }
        }
        var expected = ReadStamp(expectedFile,"VOLUME_EXPECTATION_MISSING");
        if (expected != ReadStamp(actualFile,"VOLUME_UNKNOWN"))
            throw Refuse("VOLUME_MISMATCH","The mounted data is not the independently enrolled volume.");
    }

    public static bool Enabled(string? generation, string? enrolled = null, bool requireEnrollment = false)
    {
        if (enrolled != null && (enrolled != "v2" || generation != enrolled))
            throw Refuse("GENERATION_MISMATCH", "Configured generation does not match the independently enrolled v2 host.");
        if (requireEnrollment && generation == "v2" && enrolled is null)
            throw Refuse("ENROLLMENT_MISSING", "Production v2 requires independent enrollment outside the data volume.");
        return generation switch
        {
            null or "v1" => false, "v2" => true,
            _ => throw Refuse("GENERATION_UNKNOWN", "Unrecognized DatabaseStartup:Generation. Migration is disabled.")
        };
    }

    public static void CheckArguments(bool v2, string[] args, bool isDevelopment)
    {
        if (v2 && (args.Length != 0 && args is not ["--gf3-maintenance-migrate"] and not ["--gf3-maintenance-health"]
                and not ["--gfctl-v2-verify-restore"] && !(isDevelopment && args is ["--gf3-e2e"])))
            throw new InvalidOperationException("Unrecognized v2 startup mode; refused before database access.");
        if (!v2 && args.Any(a => a.StartsWith("--gfctl-v2", StringComparison.Ordinal)))
            throw new InvalidOperationException("This operation requires explicit DatabaseStartup:Generation=v2.");
        if (!v2 && args.Any(a => a.StartsWith("--gf3-maintenance", StringComparison.Ordinal)) &&
            args is not ["--gf3-maintenance-migrate"] and not ["--gf3-maintenance-health"])
            throw new InvalidOperationException("Unrecognized maintenance invocation.");
    }

    public static string RequiredDigest(string? v, string name) =>
        v is {Length: 64} && v.All(c => c is >= '0' and <= '9' or >= 'a' and <= 'f') ? v :
            throw Refuse("EXPECTED_DIGEST_INVALID", $"Missing or invalid trusted {name} (64 lowercase hex characters).");

    private static void Frame(IncrementalHash h, string? value)
    {
        var bytes = value is null ? [] : Encoding.UTF8.GetBytes(value);
        Span<byte> size = stackalloc byte[4];
        BinaryPrimitives.WriteInt32BigEndian(size, value is null ? -1 : bytes.Length);
        h.AppendData(size); h.AppendData(bytes);
    }

    // Normalize CRLF only outside SQL literals and quoted identifiers. A newline inside
    // a default, trigger body string, or quoted identifier remains part of its identity.
    private static string DdlNewlines(string sql)
    {
        var b = new StringBuilder(); char close = '\0';
        for (int i = 0; i < sql.Length; i++)
        {
            char c = sql[i];
            if (close != '\0')
            {
                if (c == close)
                {
                    if (i + 1 < sql.Length && sql[i + 1] == close && close != ']') { b.Append(c); i++; }
                    else close = '\0';
                }
            }
            else if (c is '\'' or '"' or (char)96 or '[') close = c == '[' ? ']' : c;
            else if (c == '\r' && i + 1 < sql.Length && sql[i + 1] == '\n') { i++; c = '\n'; }
            b.Append(c);
        }
        return b.ToString();
    }

    public static async Task<string> CatalogDigestAsync(SqliteConnection connection, CancellationToken ct = default, SqliteTransaction? snapshot = null)
    {
        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        hash.AppendData(Encoding.ASCII.GetBytes(CatalogVersion + "\0"));
        await using var q = connection.CreateCommand();
        q.Transaction = snapshot;
        q.CommandText = """
            SELECT type,name,tbl_name,sql FROM main.sqlite_schema
            WHERE substr(lower(name),1,7) <> 'sqlite_' AND name <> '__EFMigrationsLock'
            ORDER BY type COLLATE BINARY, name COLLATE BINARY
            """;
        await using var rows = await q.ExecuteReaderAsync(ct);
        while (await rows.ReadAsync(ct))
            for (int i = 0; i < 4; i++) Frame(hash, rows.IsDBNull(i) ? null : i == 3 ? DdlNewlines(rows.GetString(i)) : rows.GetString(i));
        return Convert.ToHexStringLower(hash.GetHashAndReset());
    }

    public static string HistoryDigest(IEnumerable<string> ids)
    {
        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        hash.AppendData(Encoding.ASCII.GetBytes(HistoryVersion + "\0"));
        foreach (var id in ids) Frame(hash, id);
        return Convert.ToHexStringLower(hash.GetHashAndReset());
    }

    // Only the engine's private, read-only health container has this fixed data contract.
    // The engine proves the fence, stopped writers, checkpoint, volume identity and source stamps.
    private const string FencedHealthDatabase = "/data/SQLite.db";
    internal static string FencedHealthContextDataSource => FencedHealthDataSource(FencedHealthDatabase);
    private static string FencedHealthDataSource(string file) => new Uri(Path.GetFullPath(file)).AbsoluteUri + "?immutable=1";

    // Be stricter than SQLite: an existing sidecar, even empty, is ambiguous. Never remove it.
    // File.Exists is unsuitable here: it also returns false for access errors and dangling links.
    internal static (long Length, DateTime WriteUtc) FencedHealthBasis(string path)
    {
        try
        {
            if (!Path.IsPathFullyQualified(path) || Path.GetFileName(path) != "SQLite.db" ||
                (File.GetAttributes(Path.GetDirectoryName(path)!) & (FileAttributes.Directory | FileAttributes.ReparsePoint))
                    != FileAttributes.Directory)
                throw Refuse("CHECKPOINT_UNPROVEN", "Invalid checkpoint directory or name.");
            foreach (var suffix in new[] { "-wal", "-shm", "-journal" })
            {
                try { _ = File.GetAttributes(path + suffix); }
                catch (FileNotFoundException) { continue; }
                throw Refuse("CHECKPOINT_UNPROVEN", "A SQLite sidecar exists; checkpointed health is unavailable.");
            }
            var info = new FileInfo(path);
            if ((File.GetAttributes(path) & (FileAttributes.Directory | FileAttributes.ReparsePoint | FileAttributes.Device)) != 0 ||
                info.Length < 100)
                throw Refuse("CHECKPOINT_UNPROVEN", "Expected an existing, non-linked SQLite file.");
            Span<byte> header = stackalloc byte[20];
            using var f = File.OpenRead(path);
            f.ReadExactly(header);
            if (!header[..16].SequenceEqual("SQLite format 3\0"u8) || header[18] != header[19] || header[18] is not (1 or 2))
                throw Refuse("CHECKPOINT_UNPROVEN", "Invalid SQLite header for checkpointed health.");
            return (info.Length, info.LastWriteTimeUtc);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        { throw Refuse("CHECKPOINT_UNPROVEN", "Cannot establish the checkpointed SQLite state."); }
    }

    // mountinfo field 6 describes this mount; a read-only bind can have a writable backing
    // superblock. A second /data or any submount makes the database view ambiguous.
    internal static int? FencedDataMountId(IEnumerable<string> lines)
    {
        int? found = null;
        int count = 0;
        foreach (var line in lines)
        {
            if (++count > 8192 || line.Length is 0 or > 65536) return null;
            var fields = line.Split(' ');
            if (fields.Length < 10 || fields.Any(string.IsNullOrEmpty) || Array.IndexOf(fields, "-") != fields.Length - 4 ||
                !int.TryParse(fields[0], out var id) || id <= 0 || !int.TryParse(fields[1], out _) ||
                !fields[4].StartsWith('/')) return null;
            if (fields[4].StartsWith("/data/", StringComparison.Ordinal)) return null;
            if (fields[4] != "/data") continue;
            var flags = fields[5].Split(',');
            if (found.HasValue || flags.Count(f => f == "ro") != 1 || flags.Contains("rw")) return null;
            found = id;
        }
        return found;
    }

    private static int RequiredFencedDataMount()
    {
        try
        {
            if (OperatingSystem.IsLinux() && FencedDataMountId(File.ReadLines("/proc/self/mountinfo")) is int id) return id;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException) { }
        throw Refuse("CHECKPOINT_UNPROVEN", "Private health requires the exact unoverlaid read-only /data mount.");
    }

    internal static async Task VerifyFencedMaintenanceHealthAsync(AppDbContext db, string schema, CancellationToken ct = default)
    {
        int mount = RequiredFencedDataMount();
        await VerifyFencedHealthFileAsync(db, FencedHealthDatabase, schema, ct);
        if (RequiredFencedDataMount() != mount)
            throw Refuse("CHECKPOINT_UNPROVEN", "The private data mount changed during verification.");
    }

    // Internal path seam for isolated test files only; the operator-facing entry always uses FencedHealthDatabase.
    internal static async Task VerifyFencedHealthFileAsync(AppDbContext db, string path, string schema, CancellationToken ct = default)
    {
        var before = FencedHealthBasis(path);
        await VerifyCoreAsync(db, path, FencedHealthDataSource(path), schema, null, ct);
        if (FencedHealthBasis(path) != before)
            throw Refuse("CHECKPOINT_UNPROVEN", "The checkpoint changed during private verification.");
    }

    // Ordinary startup, restore and migration verification must always read committed WAL pages.
    public static Task VerifyAsync(AppDbContext db, string path, string expectedSchema,
        string? expectedBeforeHistory = null, CancellationToken ct = default) =>
        VerifyCoreAsync(db, path, path, expectedSchema, expectedBeforeHistory, ct);

    private static async Task VerifyCoreAsync(AppDbContext db, string path, string source, string expectedSchema,
        string? expectedBeforeHistory, CancellationToken ct)
    {
        RequiredDigest(expectedSchema, "schema fingerprint");
        if (expectedBeforeHistory is not null) RequiredDigest(expectedBeforeHistory, "pre-migration history");
        if (!File.Exists(path) || new FileInfo(path).Length == 0)
            throw Refuse("DATABASE_MISSING", "Missing existing database; implicit initialization is disabled.");
        await using var c = new SqliteConnection(new SqliteConnectionStringBuilder
            { DataSource = source, Mode = SqliteOpenMode.ReadOnly, Pooling = false, DefaultTimeout = 5 }.ToString());
        await c.OpenAsync(ct);
        // One deferred read snapshot; schema and history must be observations of the same state.
        using var snapshot = c.BeginTransaction(deferred: true);
        async Task<List<string>> Query(string sql)
        {
            await using var q = c.CreateCommand(); q.Transaction = snapshot; q.CommandText = sql;
            var rows = new List<string>();
            await using var r = await q.ExecuteReaderAsync(ct);
            while (await r.ReadAsync(ct)) rows.Add(r.GetString(0));
            return rows;
        }
        if (!(await Query("PRAGMA quick_check(1)")).SequenceEqual(new[] { "ok" }) ||
            (await Query("SELECT 'violation' FROM pragma_foreign_key_check LIMIT 1")).Count != 0)
            throw Refuse("INTEGRITY_FAILED", "SQLite integrity or FK check failed.");
        var lockTypes = await Query("SELECT type FROM sqlite_schema WHERE name='__EFMigrationsLock'");
        if (lockTypes.Count > 0)
        {
            if (!lockTypes.SequenceEqual(new[]{"table"}) || !(await Query("""
                SELECT name||'|'||type||'|'||[notnull]||'|'||pk||'|'||hidden
                FROM pragma_table_xinfo('__EFMigrationsLock') ORDER BY cid
                """)).SequenceEqual(new[]{"Id|INTEGER|1|1|0","Timestamp|TEXT|1|0|0"}))
                throw Refuse("LOCK_UNKNOWN", "Unknown EF lock representation; runner ownership must be reviewed.");
            if ((await Query("SELECT 'locked' FROM __EFMigrationsLock LIMIT 1")).Count > 0)
                throw Refuse("LOCK_HELD", "EF migration lock present; inspect the runner. No lock was removed.");
        }
        var target = db.Database.GetMigrations().ToArray();
        var historyType = await Query("SELECT type FROM sqlite_schema WHERE name='__EFMigrationsHistory'");
        if (!historyType.SequenceEqual(new[]{"table"}))
            throw Refuse("HISTORY_MISSING", "Data volume has no known EF history table.");
        var ids = await Query($"SELECT MigrationId FROM __EFMigrationsHistory ORDER BY MigrationId COLLATE BINARY LIMIT {target.Length+1}");
        if (ids.Count > target.Length)
            throw Refuse("HISTORY_NEWER", "The database history is newer than the running image.");
        if (!ids.SequenceEqual(target.Take(ids.Count)))
            throw Refuse("HISTORY_DIVERGED", "The database is not a prefix of this image's compiled migrations.");
        if (expectedBeforeHistory is null && ids.Count < target.Length)
            throw Refuse("MIGRATIONS_PENDING", "Ordinary startup cannot apply pending migrations.");
        if (expectedBeforeHistory is not null && HistoryDigest(ids) != expectedBeforeHistory)
            throw Refuse("HISTORY_UNAUTHORIZED", "The database history differs from the authorized migration input.");
        if (await CatalogDigestAsync(c, ct, snapshot) != expectedSchema)
            throw Refuse("SCHEMA_MISMATCH", "SQLite schema differs from the trusted catalog fingerprint.");
        snapshot.Commit();
    }
}
