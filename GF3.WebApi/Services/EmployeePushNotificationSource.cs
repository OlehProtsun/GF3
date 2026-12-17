using System.Text.Json;
using BusinessLogicLayer.Contracts.Employees;
using BusinessLogicLayer.Services;
using BusinessLogicLayer.Services.Abstractions;
using DataAccessLayer.Models;
using DataAccessLayer.Models.DataBaseContext;
using DataAccessLayer.Models.Enums;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Options;
using WebApi.ShiftSwaps;
using WebApi.Controllers;

namespace WebApi.Services;

public sealed record EmployeePushCandidate(string NotificationId, DateTimeOffset OccurredAtUtc, string Title, string Body, string Url, string Tone)
{
    public DateTimeOffset? ExpiresAtUtc { get; init; }
}

public interface IEmployeePushNotificationSource
{
    Task<IReadOnlyList<EmployeePushCandidate>> GetCurrentAsync(int employeeId, DateTimeOffset nowUtc, CancellationToken ct);
}

public sealed class EmployeePushNotificationSource(AppDbContext db, IOptions<Microsoft.AspNetCore.Mvc.JsonOptions> jsonOptions,
    ILogger<EmployeePushNotificationSource>? logger = null,
    IEmploymentContractPolicyService? contractPolicy = null) : IEmployeePushNotificationSource
{
    private string Timestamp(DateTimeOffset value) => JsonSerializer.Serialize(value, jsonOptions.Value.JsonSerializerOptions).Trim('"');

    public async Task<IReadOnlyList<EmployeePushCandidate>> GetCurrentAsync(int employeeId, DateTimeOffset nowUtc, CancellationToken ct)
    {
        if (!await db.Employees.AnyAsync(x => x.Id == employeeId && !x.IsDeleted, ct))
        {
            logger?.LogDebug("Employee push source {EmployeeId}: invalid recipient.", employeeId);
            return [];
        }
        var language = await db.EmployeeAccounts.AsNoTracking().Where(x => x.EmployeeId == employeeId).Select(x => x.Language).FirstOrDefaultAsync(ct);
        var messages = new EmployeePushMessages(language);
        var result = new List<EmployeePushCandidate>();
        var legacyWithoutKnownEvent = new HashSet<string>(StringComparer.Ordinal);
        var cutoff = nowUtc - EmployeeNotificationRetention.Duration;
        var decisions = await ShiftCorrectionRules.ReviewedSince(db, cutoff).AsNoTracking()
            .Where(item => item.EmployeeId == employeeId)
            .Select(item => new { item.Id, item.Status, item.Operation, item.RemovalSnapshotJson, item.ReviewedAtUtc, item.Schedule.Name,
                item.Schedule.Year, item.Schedule.Month, item.DayOfMonth,
                From = item.RequestedFromTime ?? item.OriginalFromTime,
                To = item.RequestedToTime ?? item.OriginalToTime })
            .ToListAsync(ct);
        foreach (var decision in decisions)
        {
            var removal = ShiftCorrectionRules.TryReadRemovalSnapshot(decision.RemovalSnapshotJson);
            var year = removal?.Year ?? decision.Year;
            var month = removal?.Month ?? decision.Month;
            if (decision.ReviewedAtUtc is not { } reviewed || reviewed <= cutoff || reviewed > nowUtc ||
                year is < 1 or > 9999 || month is < 1 or > 12 ||
                decision.DayOfMonth < 1 || decision.DayOfMonth > DateTime.DaysInMonth(year, month)) continue;
            var approved = decision.Status == ShiftCorrectionStatus.Approved;
            var kind = approved ? EmployeePushMessageKind.CorrectionApproved : EmployeePushMessageKind.CorrectionRejected;
            var message = messages.Format(kind, decision.Name, year, month,
                day: decision.DayOfMonth, from: decision.From, to: decision.To,
                dayOff: decision.Operation == ShiftCorrectionOperation.RemoveShift);
            result.Add(new($"correction-{(approved ? "approved" : "rejected")}:{decision.Id}", reviewed,
                message.Title, message.Body, "/schedule", "schedule"));
        }
        var schedules = await db.Schedules.AsNoTracking()
            .Where(x => x.PublicationStatus == SchedulePublicationStatus.Public && x.Employees.Any(e => e.EmployeeId == employeeId))
            .Select(x => new { x.Id, x.PublishedAtUtc, x.Name, x.Year, x.Month }).ToListAsync(ct);
        foreach (var schedule in schedules)
            if (schedule.PublishedAtUtc is { } published)
            {
                var message = messages.Format(EmployeePushMessageKind.Schedule, schedule.Name, schedule.Year, schedule.Month);
                result.Add(new($"schedule-public:{schedule.Id}:{Timestamp(published)}", published, message.Title, message.Body, "/schedule", "schedule"));
            }

        var memberships = await db.AvailabilityGroupMembers.AsNoTracking()
            .Where(m => m.EmployeeId == employeeId && m.AvailabilityGroup.PublicationStatus == AvailabilityPublicationStatus.Public)
            .Select(m => new
            {
                Member = m, Group = m.AvailabilityGroup,
                HasFilledDay = m.Days.Any(d => d.Kind != AvailabilityKind.NONE ||
                    d.IntervalStr != null && d.IntervalStr.Trim() != "" && d.IntervalStr.Trim() != "-"),
            }).ToListAsync(ct);
        bool? automatic = null;
        foreach (var membership in memberships)
        {
            var member = membership.Member;
            var group = membership.Group;
            if (group.VisibleFromUtc > nowUtc)
            {
                logger?.LogDebug("Employee push availability {GroupId} for {EmployeeId} skipped: not yet visible.", group.Id, employeeId);
                continue;
            }
            if (AvailabilityNotificationTiming.OccurredAt(group, member) is not { } occurred) continue;
            if (!AvailabilityNotificationTiming.HasKnownEvent(group, member))
            {
                legacyWithoutKnownEvent.Add(AvailabilityNotificationTiming.Id(group));
                logger?.LogDebug("Employee push availability {GroupId} for {EmployeeId}: unknown legacy publication; no backfill.", group.Id, employeeId);
            }
            var message = messages.Format(EmployeePushMessageKind.Availability, group.Name, group.Year, group.Month,
                group.VisibleToUtc, group.VisibleToUtc < nowUtc);
            var publicationId = AvailabilityNotificationTiming.Id(group);
            result.Add(new(publicationId, occurred, message.Title, message.Body, "/availability", "availability"));

            if (group.VisibleToUtc is not { } deadline || deadline <= nowUtc || deadline - nowUtc > TimeSpan.FromHours(24))
                continue;
            var reminder = AvailabilityReminderSchedule.Build(publicationId, occurred, group.VisibleFromUtc, deadline,
                member.EmployeeLastModifiedAtUtc, membership.HasFilledDay)
                .FirstOrDefault(r => r.OccurredAtUtc <= nowUtc && nowUtc < r.ExpiresAtUtc);
            if (reminder is null) continue;
            automatic ??= await (contractPolicy ?? new EmploymentContractPolicyService(db))
                .IsRuleActiveAsync(employeeId, EmploymentContractRule.AutomaticWeekdayAvailability, ct);
            if (automatic.Value) continue;
            var alert = messages.FormatAvailabilityReminder(group.Name, group.Year, group.Month, deadline, reminder.Hours);
            result.Add(new(reminder.NotificationId, reminder.OccurredAtUtc, alert.Title, alert.Body, "/availability", "availability")
            {
                ExpiresAtUtc = reminder.ExpiresAtUtc,
            });
        }

        var inboxOnly = new List<(string NotificationId, DateTimeOffset OccurredAtUtc, EmployeePushCandidate? Candidate)>();
        var overdueOffers = await db.ShiftSwapRequests.AsNoTracking()
            .Where(swap => swap.FromEmployeeId == employeeId && swap.Visibility == ShiftSwapVisibility.Public && !swap.IsManagerCreated &&
                (swap.Schedule.PublicationStatus == SchedulePublicationStatus.Public ||
                    swap.Status != ShiftSwapStatus.Open && swap.ScheduleSlotId == null && swap.ArchivedViewsJson != null) &&
                (swap.Status != ShiftSwapStatus.Open || swap.ScheduleSlot != null && swap.ScheduleSlot.ScheduleId == swap.ScheduleId) &&
                swap.OverdueNotifiedAtUtc > cutoff.UtcDateTime && swap.OverdueNotifiedAtUtc <= nowUtc.UtcDateTime)
            .Select(swap => new
            {
                swap.Id, swap.Status, swap.Schedule.Year, swap.Schedule.Month,
                Day = swap.ScheduleSlot == null ? (int?)null : swap.ScheduleSlot.DayOfMonth,
                Occurred = swap.OverdueNotifiedAtUtc!.Value, RolloutDeadline = swap.AutoCancelAtUtc,
            })
            .ToListAsync(ct);
        foreach (var offer in overdueOffers)
        {
            var id = $"swap-overdue:{offer.Id}";
            var occurred = new DateTimeOffset(offer.Occurred, TimeSpan.Zero);
            if (offer.Status != ShiftSwapStatus.Open)
            {
                inboxOnly.Add((id, occurred, null));
                continue;
            }

            if (offer.Day is not { } day ||
                !EmployeeSwapDeadlines.TryGet(offer.Year, offer.Month, day, out var overdueAt, out var ordinaryDeadline) ||
                overdueAt > nowUtc.UtcDateTime) continue;
            var deadline = new DateTimeOffset(EmployeeSwapDeadlines.EffectiveDeadline(ordinaryDeadline, offer.RolloutDeadline));
            if (deadline <= nowUtc)
            {
                inboxOnly.Add((id, occurred, null));
                continue;
            }
            var message = messages.FormatOverdueSwap(new DateOnly(offer.Year, offer.Month, day), deadline);
            result.Add(new(id, occurred, message.Title, message.Body, $"/swap?swapId={offer.Id}", "swap")
            {
                ExpiresAtUtc = deadline,
            });
        }

        var rejectedOffers = await db.ShiftSwapRequests.AsNoTracking()
            .Where(swap => swap.Status == ShiftSwapStatus.Rejected && swap.Visibility == ShiftSwapVisibility.Private &&
                !swap.IsManagerCreated && swap.FromEmployeeId == employeeId && swap.ArchivedViewsJson != null &&
                swap.RejectedAtUtc > cutoff.UtcDateTime && swap.RejectedAtUtc <= nowUtc.UtcDateTime)
            .Select(swap => new { swap.Id, swap.ArchivedViewsJson, Occurred = swap.RejectedAtUtc!.Value })
            .ToListAsync(ct);
        foreach (var offer in rejectedOffers)
        {
            var swap = ShiftSwapArchive.ReadView(offer.ArchivedViewsJson!, employeeId);
            var message = messages.Format(EmployeePushMessageKind.RejectedPrivateSwap,
                swap.TargetEmployeeName ?? string.Empty, swap.Year, swap.Month, day: swap.DayOfMonth,
                from: swap.FromTime, to: swap.ToTime);
            result.Add(new($"swap-rejected:{offer.Id}", new DateTimeOffset(offer.Occurred, TimeSpan.Zero),
                message.Title, message.Body, $"/swap?swapId={offer.Id}", "swap"));
        }

        var sharedContainers = db.Schedules.Where(x => x.PublicationStatus == SchedulePublicationStatus.Public && x.Employees.Any(e => e.EmployeeId == employeeId)).Select(x => x.ContainerId);
        var swaps = await db.ShiftSwapRequests.AsNoTracking().Where(x =>
            (x.Schedule.PublicationStatus == SchedulePublicationStatus.Public ||
                x.Status != ShiftSwapStatus.Open && x.ScheduleSlotId == null && x.ArchivedViewsJson != null) &&
            (x.Status == ShiftSwapStatus.Accepted && x.FromEmployeeId == employeeId ||
                x.Status == ShiftSwapStatus.Open && x.FromEmployeeId != employeeId &&
                x.Schedule.Slots.Any(slot => slot.Id == x.ScheduleSlotId) &&
                (x.RefreshedAtUtc == null || x.Schedule.AllowSwap &&
                    x.ScheduleSlot!.EmployeeId == null && x.ScheduleSlot.Status == SlotStatus.UNFURNISHED &&
                    !db.ContractShiftApprovalRequests.Any(approval =>
                        approval.ShiftSwapRequestId == x.Id && approval.Kind == "claim" && approval.Status == "pending")) &&
                (x.TargetEmployeeId == employeeId || x.Visibility == ShiftSwapVisibility.Public && sharedContainers.Contains(x.Schedule.ContainerId))))
            .Select(x => new { x.Id, x.Status, x.CreatedAtUtc, x.RefreshedAtUtc, x.AcceptedAtUtc, x.IsManagerCreated,
                x.Schedule.Name, x.Schedule.Year, x.Schedule.Month, Day = x.ScheduleSlot == null ? (int?)null : x.ScheduleSlot.DayOfMonth,
                From = x.OfferedFromTime ?? (x.ScheduleSlot == null ? null : x.ScheduleSlot.FromTime),
                To = x.OfferedToTime ?? (x.ScheduleSlot == null ? null : x.ScheduleSlot.ToTime) }).ToListAsync(ct);
        var archivedIds = swaps.Where(swap => swap.Status == ShiftSwapStatus.Accepted && swap.Day is null &&
                swap.AcceptedAtUtc > cutoff && swap.AcceptedAtUtc <= nowUtc)
            .Select(swap => swap.Id).ToArray();
        var archives = archivedIds.Length == 0 ? [] : await db.ShiftSwapHistories.AsNoTracking()
            .Where(item => archivedIds.Contains(item.SourceShiftSwapRequestId))
            .ToDictionaryAsync(item => item.SourceShiftSwapRequestId, ct);
        foreach (var swap in swaps)
        {
            if (swap.Status == ShiftSwapStatus.Accepted && swap.AcceptedAtUtc is { } accepted)
            {
                var archive = archives.GetValueOrDefault(swap.Id);
                var message = messages.Format(EmployeePushMessageKind.AcceptedSwap, archive?.ScheduleName ?? swap.Name,
                    archive?.Year ?? swap.Year, archive?.Month ?? swap.Month, day: archive?.DayOfMonth ?? swap.Day,
                    from: archive?.FromTime ?? swap.From, to: archive?.ToTime ?? swap.To);
                result.Add(new($"swap-accepted:{swap.Id}", accepted, message.Title, message.Body, $"/swap?swapId={swap.Id}", "swap"));
            }
            else if (swap.Status == ShiftSwapStatus.Open)
            {
                var manual = swap.IsManagerCreated;
                var id = $"{(manual ? "open-shift" : "swap-public")}:{swap.Id}";
                var occurred = swap.CreatedAtUtc;
                if (manual)
                {
                    if (swap.Day is not { } day || !ShiftSwapRules.IsBeforeManualOfferEnd(swap.Year, swap.Month, day, swap.To, nowUtc))
                        continue;
                    if (swap.RefreshedAtUtc is { } refreshed)
                    {
                        id += $":{Timestamp(refreshed)}";
                        occurred = refreshed;
                    }
                }
                var message = messages.Format(manual ? EmployeePushMessageKind.OpenShift : EmployeePushMessageKind.Swap,
                    swap.Name, swap.Year, swap.Month, day: swap.Day, from: swap.From, to: swap.To);
                result.Add(new(id, occurred,
                    message.Title, message.Body, $"/swap?swapId={swap.Id}", "swap"));
            }
        }
        logger?.LogDebug("Employee push source {EmployeeId}: {Expired} expired and {Future} future events excluded.",
            employeeId, result.Count(x => x.OccurredAtUtc <= cutoff), result.Count(x => x.OccurredAtUtc > nowUtc));
        return result.Select(candidate => (candidate.NotificationId, candidate.OccurredAtUtc, Candidate: (EmployeePushCandidate?)candidate))
            .Concat(inboxOnly)
            .Where(x => x.OccurredAtUtc > cutoff && x.OccurredAtUtc <= nowUtc)
            .DistinctBy(x => x.NotificationId).OrderByDescending(x => x.OccurredAtUtc).ThenBy(x => x.NotificationId, StringComparer.Ordinal).Take(80)
            .Where(x => !legacyWithoutKnownEvent.Contains(x.NotificationId))
            .Select(x => x.Candidate).OfType<EmployeePushCandidate>().ToArray();
    }
}
