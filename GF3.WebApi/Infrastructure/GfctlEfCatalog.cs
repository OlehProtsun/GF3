using DataAccessLayer.Models.DataBaseContext;
using Microsoft.Data.Sqlite;
using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Infrastructure;
using Microsoft.EntityFrameworkCore.Migrations;
using Microsoft.EntityFrameworkCore.Migrations.Operations;
using System.Collections;
using System.Globalization;
using System.Text.Json;

namespace WebApi.Infrastructure;

// Run this against the candidate ASSEMBLY in an isolated lab. Its output is evidence,
// never an authorization. The host compares it with its own enrolled prefix & policy.
public static class GfctlEfCatalog
{
    private static object? Scalar(object? value) => value switch
    {
        null => null,
        Type type => type.FullName,
        byte[] bytes => new { bytes = Convert.ToBase64String(bytes) },
        Array { Rank: > 1 } matrix => new { shape = Enumerable.Range(0, matrix.Rank).Select(matrix.GetLength),
            values = matrix.Cast<object?>().Select(Scalar) },
        MigrationOperation op => Operation(op),
        string or bool or int or long or short or byte or double or decimal or float => value,
        IEnumerable seq when value is not string => seq.Cast<object?>().Select(Scalar).ToArray(),
        Enum e => e.ToString(),
        DateTime date => date.ToString("O", CultureInfo.InvariantCulture),
        DateTimeOffset stamp => stamp.ToString("O", CultureInfo.InvariantCulture),
        Guid guid => guid.ToString("D"),
        _ => throw new NotSupportedException("Unrepresented EF operation value: " + value.GetType().Name)
    };

    private static SortedDictionary<string, object?> Operation(MigrationOperation op)
    {
        var result = new SortedDictionary<string, object?>(StringComparer.Ordinal)
        {
            ["kind"] = op.GetType().Name,
            ["annotations"] = op.GetAnnotations().OrderBy(x => x.Name, StringComparer.Ordinal)
                .ToDictionary(x => x.Name, x => Scalar(x.Value)),
        };
        foreach (var p in op.GetType().GetProperties(System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.Public))
        {
            if (p.GetMethod is null || p.GetIndexParameters().Length != 0 || p.Name == "IsReadOnly") continue;
            result[p.Name] = Scalar(p.GetValue(op));
        }
        return result;
    }

    public static object Describe(AppDbContext db)
    {
        var provider = db.Database.ProviderName ?? throw new InvalidOperationException("Missing provider");
        var assembly = db.GetService<IMigrationsAssembly>();
        var generator = db.GetService<IMigrationsSqlGenerator>();
        var initializer = db.GetService<IModelRuntimeInitializer>();
        var options = db.GetService<IDbContextOptions>().FindExtension<CoreOptionsExtension>();
        var migrations = new List<object>();
        foreach (var (id, type) in assembly.Migrations.OrderBy(x => x.Key, StringComparer.Ordinal))
        {
            var migration = assembly.CreateMigration(type, provider);
            try
            {
                var operations = migration.UpOperations.Select(Operation).ToArray();
                var model = initializer.Initialize(migration.TargetModel, designTime: true);
                var sql = generator.Generate(migration.UpOperations, model).Select(c => new
                    { text = c.CommandText.Replace("\r\n", "\n"), suppressTransaction = c.TransactionSuppressed }).ToArray();
                migrations.Add(new { id, operations, commands = sql });
            }
            catch (Exception ex) when (ex is NotSupportedException or InvalidOperationException)
            {
                // Refuse to invent SQL or infer operation effects for unknown providers/types.
                throw new InvalidOperationException($"EF extraction is incomplete at {id}; registration/qualification blocked.", ex);
            }
        }
        return new { format = "gfctl-ef/v1", provider,
            providerVersion = typeof(SqliteDbContextOptionsBuilderExtensions).Assembly.GetName().Version!.ToString(),
            efVersion = typeof(Migration).Assembly.GetName().Version!.ToString(),
            nativeSqlite = new SqliteConnection().ServerVersion,
            hasRuntimeSeed = options?.Seeder is not null || options?.AsyncSeeder is not null, migrations };
    }

    public static void WriteIsolatedCatalog()
    {
        var options = new DbContextOptionsBuilder<AppDbContext>();
        DataAccessLayer.Models.DataBaseContext.Extensions.ConfigureSqlite(options, "Data Source=:memory:");
        using var db = new AppDbContext(options.Options);
        Console.WriteLine(JsonSerializer.Serialize(Describe(db)));
    }
}
