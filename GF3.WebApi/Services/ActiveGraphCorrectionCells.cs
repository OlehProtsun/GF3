using DataAccessLayer.Models;
using DataAccessLayer.Models.DataBaseContext;
using DataAccessLayer.Models.Enums;
using Microsoft.EntityFrameworkCore;
using WebApi.ShiftSwaps;

namespace WebApi.Services;

// Replay only the current branch; an edit followed by typing the old hours is not an approval.
internal static class ActiveGraphCorrectionCells
{
    internal static async Task<Dictionary<int, string>> ReadAsync(AppDbContext db, int graphId, CancellationToken ct)
    {
        var approved = await db.ShiftCorrectionRequests.AsNoTracking()
            .Where(item => item.ScheduleId == graphId && item.Status == ShiftCorrectionStatus.Approved)
            .ToDictionaryAsync(item => item.Id, ct);
        if (approved.Count == 0) return [];
        var current = await db.ScheduleVersionStates.AsNoTracking().Where(state => state.ScheduleId == graphId)
            .Select(state => state.CurrentVersionId).SingleOrDefaultAsync(ct);
        if (current is null) return [];
        var graph = await db.Schedules.AsNoTracking().Where(item => item.Id == graphId)
            .Select(item => new
            {
                item.Year, item.Month, item.ShopId, item.Note,
                Slots = item.Slots.Where(slot => slot.EmployeeId.HasValue)
                    .Select(slot => new ScheduleVersionSlotSnapshot(slot.DayOfMonth, slot.SlotNo,
                        slot.FromTime, slot.ToTime, slot.EmployeeId, "")).ToList(),
            }).SingleAsync(ct);
        var versions = await db.ScheduleVersions.AsNoTracking().Where(item => item.ScheduleId == graphId)
            .ToDictionaryAsync(item => item.Id, ct);
        var watched = approved.Values.Select(item => (item.EmployeeId, Day: item.DayOfMonth)).ToHashSet();
        var values = ActiveGraphSwapCells.ReadValues(graph.Slots, graph.Note, watched);
        var result = new Dictionary<int, string>();
        // For pre-marker versions, only the first commit following a review can be its source.
        var chronological = versions.Values.OrderBy(version => version.VersionNumber).ToArray();
        var legacy = approved.Values.Where(item => item.ReviewedAtUtc.HasValue)
            .GroupBy(item => chronological.FirstOrDefault(version => version.CreatedAtUtc >= item.ReviewedAtUtc)?.Id ?? 0)
            .ToDictionary(group => group.Key, group => group.ToArray());
        var visited = new HashSet<int>();
        for (var id = current; id.HasValue && watched.Count > 0 && visited.Add(id.Value) &&
            versions.TryGetValue(id.Value, out var version); id = version.ParentVersionId)
        {
            var snapshot = ScheduleVersionCommitService.DeserializeSnapshot(version.SnapshotJson);
            if (snapshot.Year != graph.Year || snapshot.Month != graph.Month || snapshot.ShopId != graph.ShopId) break;
            var atVersion = ActiveGraphSwapCells.ReadValues(snapshot.Slots, snapshot.Note, watched);
            watched.RemoveWhere(key => values.GetValueOrDefault(key, "") != atVersion.GetValueOrDefault(key, ""));
            var approval = snapshot.ApprovedCorrectionId is int exact ? approved.GetValueOrDefault(exact) : null;
            if (snapshot.ApprovedCorrectionId is null && snapshot.AcceptedSwapId is null &&
                legacy.GetValueOrDefault(version.Id) is [var prior] && prior.ReviewedByManagerId is not null &&
                prior.ReviewedByManagerId == version.CreatedByManagerId &&
                version.CreatedAtUtc - prior.ReviewedAtUtc <= TimeSpan.FromSeconds(10) &&
                version.ParentVersionId is int parentId && versions.TryGetValue(parentId, out var parent) &&
                MatchesLegacyChange(prior, ScheduleVersionCommitService.DeserializeSnapshot(parent.SnapshotJson), snapshot))
                approval = prior;

            if (approval is null) continue;
            var key = (approval.EmployeeId, approval.DayOfMonth);
            if (watched.Remove(key)) result[approval.Id] = values.GetValueOrDefault(key, "");
        }
        return result;
    }

    private static bool MatchesLegacyChange(ShiftCorrectionRequestModel item,
        ScheduleVersionSnapshot before, ScheduleVersionSnapshot after)
    {
        if (before.Year != after.Year || before.Month != after.Month || before.ShopId != after.ShopId) return false;
        List<(string From, string To)> Intervals(ScheduleVersionSnapshot snapshot) =>
            snapshot.Slots.Where(slot => slot.EmployeeId == item.EmployeeId && slot.DayOfMonth == item.DayOfMonth)
                .Select(slot => (slot.FromTime, slot.ToTime)).Order().ToList();
        var expected = Intervals(before);
        var actual = Intervals(after);
        if (item.Operation == ShiftCorrectionOperation.RemoveShift)
            return expected.Count > 0 && actual.Count == 0;
        if (item.RequestedFromTime is null || item.RequestedToTime is null) return false;
        if (item.OriginalFromTime is null || item.OriginalToTime is null)
        {
            if (expected.Count != 0) return false;
        }
        else if (!expected.Remove((item.OriginalFromTime, item.OriginalToTime))) return false;
        expected.Add((item.RequestedFromTime, item.RequestedToTime));
        return expected.Order().SequenceEqual(actual);
    }
}
