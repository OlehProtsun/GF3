using System.Globalization;
using DataAccessLayer.Models;
using DataAccessLayer.Models.DataBaseContext;
using DataAccessLayer.Models.Enums;
using DataAccessLayer.Repositories.Abstractions;
using Microsoft.EntityFrameworkCore;

namespace DataAccessLayer.Repositories;

/// <summary>
/// Repository for concrete schedule slots.
/// Slot replacement is implemented as one transactional batch because edit flows usually replace
/// the full slot collection for a schedule in one operation.
/// </summary>
public class ScheduleSlotRepository : GenericRepository<ScheduleSlotModel>, IScheduleSlotRepository
{
    public ScheduleSlotRepository(AppDbContext db)
        : base(db)
    {
    }

    /// <inheritdoc />
    public async Task<List<ScheduleSlotModel>> GetByScheduleAsync(int scheduleId, CancellationToken ct = default)
        => await _set
            .AsNoTracking()
            .Include(slot => slot.Employee)
            .Where(slot => slot.ScheduleId == scheduleId)
            .OrderBy(slot => slot.DayOfMonth)
            .ThenBy(slot => slot.SlotNo)
            .ToListAsync(ct)
            .ConfigureAwait(false);

    /// <inheritdoc />
    public async Task<int> ReplaceForScheduleAsync(int scheduleId, IEnumerable<ScheduleSlotModel> slots, bool overwrite, CancellationToken ct = default)
    {
        var incomingSlots = slots?.ToList() ?? [];

        await using var transaction = _db.Database.CurrentTransaction is null
            ? await _db.Database.BeginTransactionAsync(ct).ConfigureAwait(false) : null;

        var lockedCells = (await _db.ScheduleCellLocks.AsNoTracking()
            .Where(cell => cell.ScheduleId == scheduleId)
            .Select(cell => new { cell.EmployeeId, cell.DayOfMonth }).ToListAsync(ct))
            .Select(cell => ((int?)cell.EmployeeId, cell.DayOfMonth)).ToHashSet();
        bool IsLocked(ScheduleSlotModel slot) => lockedCells.Contains((slot.EmployeeId, slot.DayOfMonth));

        if (overwrite)
        {
            var protectedSlots = await GetProtectedManagerManualOfferSlotsAsync(scheduleId, ct).ConfigureAwait(false);
            var correctionCells = (await _db.ShiftCorrectionRequests.AsNoTracking()
                .Where(request => request.ScheduleId == scheduleId && request.Status == ShiftCorrectionStatus.Pending)
                .Select(request => new { request.EmployeeId, request.DayOfMonth })
                .ToListAsync(ct).ConfigureAwait(false))
                .Select(request => ((int?)request.EmployeeId, request.DayOfMonth))
                .ToHashSet();
            var existing = await _set.AsNoTracking()
                .Where(slot => slot.ScheduleId == scheduleId)
                .ToListAsync(ct).ConfigureAwait(false);
            if (correctionCells.Count != 0)
            {
                bool IsProtected(ScheduleSlotModel slot) => correctionCells.Contains((slot.EmployeeId, slot.DayOfMonth));
                var correctionSlots = existing.Where(IsProtected).ToList();
                var requested = incomingSlots.Where(IsProtected).Select(CorrectionSlotContent).Order();
                if (!requested.SequenceEqual(correctionSlots.Select(CorrectionSlotContent).Order()))
                    throw new System.ComponentModel.DataAnnotations.ValidationException("Resolve the pending correction first.");

                incomingSlots.RemoveAll(slot => IsProtected(slot));
                protectedSlots.AddRange(correctionSlots);
            }
            if (lockedCells.Count > 0)
            {
                var lockedSlots = existing.Where(IsLocked).ToList();
                if (!incomingSlots.Where(IsLocked).Select(LockedSlotContent).Order()
                    .SequenceEqual(lockedSlots.Where(slot => !correctionCells.Contains((slot.EmployeeId, slot.DayOfMonth)))
                        .Select(LockedSlotContent).Order()))
                    throw new System.ComponentModel.DataAnnotations.ValidationException("Unlock the affected schedule cells first.");

                incomingSlots.RemoveAll(slot => IsLocked(slot));
                protectedSlots.AddRange(lockedSlots.Where(slot => !correctionCells.Contains((slot.EmployeeId, slot.DayOfMonth))));
            }
            incomingSlots = ExcludeProtectedOpenOfferSlots(incomingSlots, protectedSlots);
            var slotList = PrepareSlotBatch(scheduleId, incomingSlots);
            ReserveProtectedSlotNumbers(slotList, protectedSlots);
            var protectedIds = protectedSlots.Select(slot => slot.Id).ToHashSet();
            var available = existing.Where(slot => !protectedIds.Contains(slot.Id))
                .GroupBy(slot => (slot.ScheduleId, slot.DayOfMonth, slot.SlotNo, slot.EmployeeId,
                    slot.Status, slot.FromTime, slot.ToTime))
                .ToDictionary(group => group.Key, group => new Queue<ScheduleSlotModel>(group));
            var retainedIds = new HashSet<int>(protectedIds);
            var additions = new List<ScheduleSlotModel>();
            foreach (var slot in slotList)
            {
                var key = (slot.ScheduleId, slot.DayOfMonth, slot.SlotNo, slot.EmployeeId,
                    slot.Status, slot.FromTime, slot.ToTime);
                if (available.TryGetValue(key, out var matches) && matches.TryDequeue(out var match))
                {
                    retainedIds.Add(match.Id);
                }
                else
                {
                    additions.Add(slot);
                }
            }

            foreach (var batch in existing.Where(slot => !retainedIds.Contains(slot.Id))
                .Select(slot => slot.Id).Chunk(500))
            {
                await _set.Where(slot => slot.ScheduleId == scheduleId && batch.Contains(slot.Id))
                    .ExecuteDeleteAsync(ct).ConfigureAwait(false);
            }
            if (additions.Count > 0)
            {
                await _set.AddRangeAsync(additions, ct).ConfigureAwait(false);
            }
        }
        else
        {
            if (incomingSlots.Any(IsLocked))
                throw new System.ComponentModel.DataAnnotations.ValidationException("Unlock the affected schedule cells first.");

            var slotList = PrepareSlotBatch(scheduleId, incomingSlots);
            if (slotList.Count > 0)
            {
                await _set.AddRangeAsync(slotList, ct).ConfigureAwait(false);
            }
        }

        var written = await _db.SaveChangesAsync(ct).ConfigureAwait(false);
        if (transaction is not null) await transaction.CommitAsync(ct).ConfigureAwait(false);

        // Batch replacement can leave many tracked entries in the DbContext.
        // Clearing the tracker keeps the context lightweight for subsequent operations.
        _db.ChangeTracker.Clear();
        return written;
    }

    private static (int? EmployeeId, int DayOfMonth, string FromTime, string ToTime, SlotStatus Status)
        CorrectionSlotContent(ScheduleSlotModel slot) =>
        (slot.EmployeeId, slot.DayOfMonth, slot.FromTime, slot.ToTime, slot.Status);

    private static (int? EmployeeId, int DayOfMonth, string FromTime, string ToTime) LockedSlotContent(ScheduleSlotModel slot) =>
        (slot.EmployeeId, slot.DayOfMonth, NormalizeTime(slot.FromTime), NormalizeTime(slot.ToTime));

    private static string NormalizeTime(string value) =>
        TimeSpan.TryParse(value, CultureInfo.InvariantCulture, out var time)
            ? time.ToString("c", CultureInfo.InvariantCulture)
            : value.Trim();

    private async Task<List<ScheduleSlotModel>> GetProtectedManagerManualOfferSlotsAsync(int scheduleId, CancellationToken ct)
    {
        return await _db.ShiftSwapRequests
            .AsNoTracking()
            .Where(request =>
                request.ScheduleId == scheduleId &&
                request.IsManagerCreated &&
                request.Status == ShiftSwapStatus.Open &&
                request.ScheduleSlot!.EmployeeId == null)
            .Select(request => new ScheduleSlotModel
            {
                Id = request.ScheduleSlot!.Id,
                ScheduleId = request.ScheduleSlot!.ScheduleId,
                DayOfMonth = request.ScheduleSlot!.DayOfMonth,
                SlotNo = request.ScheduleSlot!.SlotNo,
                EmployeeId = request.ScheduleSlot!.EmployeeId,
                Status = request.ScheduleSlot!.Status,
                FromTime = request.ScheduleSlot!.FromTime,
                ToTime = request.ScheduleSlot!.ToTime,
            })
            .ToListAsync(ct)
            .ConfigureAwait(false);
    }

    private static List<ScheduleSlotModel> PrepareSlotBatch(int scheduleId, IEnumerable<ScheduleSlotModel> slots)
    {
        var slotList = slots?.ToList() ?? [];
        foreach (var slot in slotList)
        {
            slot.Id = 0;
            slot.ScheduleId = scheduleId;
        }

        return slotList;
    }

    private static List<ScheduleSlotModel> ExcludeProtectedOpenOfferSlots(
        IEnumerable<ScheduleSlotModel> slots,
        IReadOnlyCollection<ScheduleSlotModel> protectedSlots)
    {
        var protectedById = protectedSlots.Where(slot => slot.EmployeeId is null).ToDictionary(slot => slot.Id);

        return slots
            .Where(slot => slot.EmployeeId is > 0 || !protectedById.TryGetValue(slot.Id, out var existing) ||
                CorrectionSlotContent(existing) != CorrectionSlotContent(slot))
            .ToList();
    }

    private static void ReserveProtectedSlotNumbers(List<ScheduleSlotModel> slots, IReadOnlyCollection<ScheduleSlotModel> protectedSlots)
    {
        if (slots.Count == 0 || protectedSlots.Count == 0)
        {
            return;
        }

        var occupiedByTime = protectedSlots
            .GroupBy(slot => new SlotTimeKey(slot.DayOfMonth, slot.FromTime, slot.ToTime))
            .ToDictionary(
                group => group.Key,
                group => group.Select(slot => slot.SlotNo).ToHashSet());

        foreach (var group in slots.GroupBy(slot => new SlotTimeKey(slot.DayOfMonth, slot.FromTime, slot.ToTime)))
        {
            if (!occupiedByTime.TryGetValue(group.Key, out var occupiedSlotNumbers))
            {
                continue;
            }

            foreach (var slot in group.OrderBy(slot => slot.SlotNo).ThenBy(slot => slot.EmployeeId ?? int.MaxValue))
            {
                while (occupiedSlotNumbers.Contains(slot.SlotNo))
                {
                    slot.SlotNo++;
                }

                occupiedSlotNumbers.Add(slot.SlotNo);
            }
        }
    }

    private readonly record struct SlotTimeKey(int DayOfMonth, string FromTime, string ToTime);
}
