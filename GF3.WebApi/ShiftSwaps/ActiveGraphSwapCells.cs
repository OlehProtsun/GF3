using BusinessLogicLayer.Schedule;
using DataAccessLayer.Models;
using DataAccessLayer.Models.DataBaseContext;
using Microsoft.EntityFrameworkCore;
using WebApi.Contracts.ShiftSwaps;
using WebApi.Services;
using ScheduleSlotModel = BusinessLogicLayer.Contracts.Models.ScheduleSlotModel;

namespace WebApi.ShiftSwaps;

internal static class ActiveGraphSwapCells
{
    private sealed record CellChange(List<(string From, string To)> Periods);

    public static async Task PopulateAsync(AppDbContext db, int graphId, List<ShiftSwapDto> log, CancellationToken ct)
    {
        var accepted = log.Where(swap => swap.Status == "accepted").ToDictionary(swap => swap.Id);
        if (accepted.Count == 0) return;

        var graph = await db.Schedules.AsNoTracking().Where(schedule => schedule.Id == graphId)
            .Select(schedule => new
            {
                schedule.Year, schedule.Month, schedule.Note,
                Slots = schedule.Slots.Where(slot => slot.EmployeeId.HasValue)
                    .Select(slot => new ScheduleVersionSlotSnapshot(slot.DayOfMonth, slot.SlotNo,
                        slot.FromTime, slot.ToTime, slot.EmployeeId, "")).ToList(),
            }).SingleAsync(ct);
        var currentVersion = await db.ScheduleVersionStates.AsNoTracking().Where(state => state.ScheduleId == graphId)
            .Select(state => state.CurrentVersionId).SingleOrDefaultAsync(ct);
        if (currentVersion is null) return;

        var changes = accepted.Values.ToDictionary(swap => swap.Id, swap => GetChanges(swap, graphId, graph.Year, graph.Month));
        var watched = changes.Values.SelectMany(cells => cells.Keys).ToHashSet();
        if (watched.Count == 0) return;

        var versions = await db.ScheduleVersions.AsNoTracking().Where(version => version.ScheduleId == graphId)
            .ToDictionaryAsync(version => version.Id, ct);
        var lineage = new Stack<ScheduleVersionModel>();
        for (var id = currentVersion; id.HasValue && versions.TryGetValue(id.Value, out var version); id = version.ParentVersionId)
            lineage.Push(version);

        var active = new Dictionary<(int EmployeeId, int Day), List<(int SwapId, CellChange Change)>>();
        var seen = new HashSet<int>();
        var previous = new Dictionary<(int EmployeeId, int Day), string>();
        while (lineage.TryPop(out var version))
        {
            var snapshot = ScheduleVersionCommitService.DeserializeSnapshot(version.SnapshotJson);
            var next = ReadValues(snapshot.Slots, snapshot.Note, watched);
            if (snapshot.Year != graph.Year || snapshot.Month != graph.Month)
            {
                active.Clear();
                previous = next;
                continue;
            }

            var acceptedId = snapshot.AcceptedSwapId ??
                FindLegacySwap(version, accepted.Values, changes, previous, next, seen, graphId);
            if (acceptedId.HasValue) seen.Add(acceptedId.Value);
            var affected = acceptedId.HasValue ? changes.GetValueOrDefault(acceptedId.Value) : null;
            foreach (var key in watched)
            {
                if (GetValue(previous, key) == GetValue(next, key)) continue;
                if (affected?.GetValueOrDefault(key) is not { } change)
                {
                    active.Remove(key);
                    continue;
                }

                if (!active.TryGetValue(key, out var events)) active[key] = events = [];
                events.RemoveAll(item => item.Change.Periods.Any(old => change.Periods.Any(current =>
                    ShiftSwapRules.TimesOverlap(old.From, old.To, current.From, current.To))));
                events.Add((acceptedId!.Value, change));
            }
            previous = next;
        }

        var persisted = ReadValues(graph.Slots, graph.Note, watched);
        foreach (var (key, events) in active)
        {
            var value = GetValue(persisted, key);
            if (value != GetValue(previous, key)) continue;
            foreach (var (swapId, _) in events)
            {
                accepted[swapId].ActiveGraphCells ??= [];
                accepted[swapId].ActiveGraphCells!.Add(new(graphId, graph.Year, graph.Month, key.EmployeeId, key.Day, value));
            }
        }
    }

    private static Dictionary<(int, int), CellChange> GetChanges(ShiftSwapDto swap, int graphId, int year, int month)
    {
        var cells = new Dictionary<(int, int), CellChange>();
        void AddLeg(int? scheduleId, int? legYear, int? legMonth, int? day, string? from, string? to)
        {
            if (scheduleId != graphId || legYear != year || legMonth != month || day is not (>= 1 and <= 31) ||
                from is null || to is null) return;
            foreach (var employeeId in new[] { swap.IsManagerCreated ? null : swap.FromEmployeeId, swap.AcceptedByEmployeeId })
            {
                if (employeeId is not > 0) continue;
                var key = (employeeId.Value, day.Value);
                if (!cells.TryGetValue(key, out var cell)) cells[key] = cell = new([]);
                cell.Periods.Add((from, to));
            }
        }

        AddLeg(swap.ScheduleId, swap.Year, swap.Month, swap.DayOfMonth, swap.FromTime, swap.ToTime);
        if (swap.RequestKind == "exchange")
            AddLeg(swap.ReturnScheduleId, swap.ReturnYear, swap.ReturnMonth, swap.ReturnDayOfMonth,
                swap.ReturnFromTime, swap.ReturnToTime);
        return cells;
    }

    internal static Dictionary<(int EmployeeId, int Day), string> ReadValues(IEnumerable<ScheduleVersionSlotSnapshot> slots,
        string? note, HashSet<(int, int)> watched)
    {
        var values = slots.Where(slot => slot.EmployeeId.HasValue && watched.Contains((slot.EmployeeId.Value, slot.DayOfMonth)))
            .GroupBy(slot => (slot.EmployeeId!.Value, slot.DayOfMonth))
            .ToDictionary(group => group.Key, group => FormatIntervals(group
                .Select(slot => new ScheduleSlotModel { FromTime = slot.FromTime, ToTime = slot.ToTime })));
        foreach (var (key, text) in ShiftSwapRules.ReadGraphTextCells(note))
            if (watched.Contains(key)) values[key] = text;
        return values;
    }

    private static string GetValue(Dictionary<(int, int), string> values, (int, int) key) => values.GetValueOrDefault(key, "");

    private static string FormatIntervals(IEnumerable<ScheduleSlotModel> slots) =>
        string.Join(", ", ScheduleMatrixEngine.MergeIntervalsForDisplay(slots).Select(slot => $"{slot.from} - {slot.to}"));

    // Older versions have no swap ID. Require the system acceptance commit and its actual before/after delta.
    private static int? FindLegacySwap(ScheduleVersionModel version, IEnumerable<ShiftSwapDto> accepted,
        Dictionary<int, Dictionary<(int, int), CellChange>> changes, Dictionary<(int, int), string> before,
        Dictionary<(int, int), string> after, HashSet<int> seen, int graphId)
    {
        if (version.CreatedByManagerId.HasValue) return null;
        var kind = version.CreatedByManagerName.StartsWith("Exchange accepted: ", StringComparison.Ordinal) ? "exchange"
            : version.CreatedByManagerName.StartsWith("Swap accepted: ", StringComparison.Ordinal) ? "give" : null;
        if (kind is null) return null;
        foreach (var swap in accepted.Where(swap => swap.RequestKind == kind && swap.AcceptedAtUtc <= version.CreatedAtUtc &&
            !seen.Contains(swap.Id)).OrderByDescending(swap => swap.AcceptedAtUtc))
        {
            var keys = changes[swap.Id].Keys;
            if (keys.Count == 0) continue;
            var source = swap.ScheduleId == graphId;
            var beforeRows = source ? swap.BeforeSnapshot : swap.ReturnBeforeSnapshot;
            var afterRows = source ? swap.AfterSnapshot : swap.ReturnAfterSnapshot;
            if (keys.All(key => Match(beforeRows, before, key) && Match(afterRows, after, key)) &&
                keys.Any(key => GetValue(before, key) != GetValue(after, key)))
                return swap.Id;
        }
        return null;

        static bool Match(ShiftSwapScheduleSnapshotDto? snapshot, Dictionary<(int, int), string> values, (int, int) key)
        {
            var row = snapshot?.Rows.FirstOrDefault(row => row.EmployeeId == key.Item1 && row.Kind == "employee");
            if (row is null) return false;
            var slots = row.DayValues.GetValueOrDefault(key.Item2, "").Split(',').Select(period => period.Split('-',
                StringSplitOptions.TrimEntries)).Where(parts => parts.Length == 2)
                .Select(parts => new ScheduleSlotModel { FromTime = parts[0], ToTime = parts[1] });
            return FormatIntervals(slots) == GetValue(values, key);
        }
    }
}
