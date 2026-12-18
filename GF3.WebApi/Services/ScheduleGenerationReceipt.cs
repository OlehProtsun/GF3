using System.Security.Cryptography;
using System.Text.Json;
using DataAccessLayer.Administration;
using Microsoft.AspNetCore.DataProtection;

namespace WebApi.Services;

// Tamper-evident per-draft provenance, not permission to write. No preview is recorded as activity.
// Empty/missing/stale proofs cannot mark a cell automatic. A new draft is rebound only by CreateGraph.
public sealed class ScheduleGenerationReceipt
{
    public sealed record Change(int Employee, int Day, string? Before, string? After);
    public sealed record Proof(string Id, int Manager, int Container, int Graph, int Shop, int Year, int Month,
        long Issued, long Epoch, Change[] Changes);
    private static IDataProtector Protector(IDataProtectionProvider provider) => provider.CreateProtector("GF3.ScheduleGenerationReceipt.v1");

    public static string? Issue(IDataProtectionProvider? provider, int manager, int container, int graph, int shop,
        int year, int month, long now, Dictionary<ScheduleModificationAudit.Cell, string> before,
        Dictionary<ScheduleModificationAudit.Cell, string> after, HashSet<(int, int)> fixedCells, long epoch = 0)
    {
        if (provider is null || manager <= 0) return null;
        var changes = before.Keys.Union(after.Keys)
            .Where(k => !fixedCells.Contains((k.EmployeeId, k.Day)) && before.GetValueOrDefault(k) != after.GetValueOrDefault(k))
            .Select(k => new Change(k.EmployeeId, k.Day, before.GetValueOrDefault(k), after.GetValueOrDefault(k))).ToArray();
        if (changes.Length == 0) return null;
        return Protect(provider, new(Guid.NewGuid().ToString("N"), manager, container, graph, shop, year, month, now, epoch, changes));
    }

    private static string? Protect(IDataProtectionProvider provider, Proof proof)
    {
        var token = Protector(provider).Protect(JsonSerializer.Serialize(proof));
        return token.Length <= 600_000 ? token : null;
    }

    public static Proof? Read(IDataProtectionProvider? provider, string? token, int manager, int container, int graph, long now)
    {
        if (provider is null || manager <= 0 || token is not { Length: > 0 and <= 600_000 }) return null;
        try
        {
            var p = JsonSerializer.Deserialize<Proof>(Protector(provider).Unprotect(token));
            return p is not null && p.Issued <= now && p.Manager == manager && p.Container == container && p.Graph == graph ? p : null;
        }
        catch (Exception ex) when (ex is CryptographicException or JsonException or FormatException) { return null; }
    }

    public static string? Rebind(IDataProtectionProvider? provider, string? token, int manager, int container, int graph,
        int shop, int year, int month, long now)
    {
        var p = Read(provider, token, manager, container, 0, now);
        return p is not null && graph > 0 && p.Shop == shop && p.Year == year && p.Month == month
            ? Protect(provider!, p with { Graph = graph }) : null;
    }
}
