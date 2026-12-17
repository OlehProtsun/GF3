using BusinessLogicLayer.Common;
using BusinessLogicLayer.Contracts.Enums;
using BusinessLogicLayer.Contracts.Models;
using BusinessLogicLayer.Generators;
using Xunit.Abstractions;

namespace GF3.Tests;

public sealed class LockedCellGenerationQualityTests(ITestOutputHelper output)
{
    private const int Days = 30;
    private const int Start = 9 * 60;
    private const int End = 22 * 60;
    private const int Staffing = 4;
    private const int DemandPerDay = Staffing * (End - Start);

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task FirstThreeDaysLockedFromBaselineRetainCoverageAndRespectLimits(bool priority)
    {
        var schedule = Schedule();
        var roster = Roster(priority);
        var unavailable = roster.SelectMany(e => Enumerable.Range(1, Days)
            .Where(day => (3 * e.EmployeeId + day) % 7 == 0)
            .Select(day => (e.EmployeeId, Day: day))).ToHashSet();
        AvailabilityGroupModel[] groups =
        [
            Availability("Employee availability", unavailable),
            Availability("Saved schedule commitments", [(1, 4), (2, 13)]),
        ];

        var baseline = await Generate(schedule, roster, groups, priority);
        // The workflow seeds locks from saved slots, which carry the graph and row identities.
        var fixedSlots = baseline.Where(slot => slot.EmployeeId.HasValue && slot.DayOfMonth <= 3)
            .Select((slot, index) => new ScheduleSlotModel
            {
                Id = index + 1, ScheduleId = schedule.Id, DayOfMonth = slot.DayOfMonth, SlotNo = slot.SlotNo,
                EmployeeId = slot.EmployeeId, FromTime = slot.FromTime, ToTime = slot.ToTime, Status = slot.Status,
            }).ToArray();
        var locked = roster.SelectMany(employee => Enumerable.Range(1, 3).Select(day =>
            new FixedScheduleCell(employee.EmployeeId, day, fixedSlots.Where(slot =>
                slot.EmployeeId == employee.EmployeeId && slot.DayOfMonth == day).ToArray()))).ToArray();
        Assert.Equal(45, locked.Length);
        Assert.Contains(locked, cell => cell.Slots.Count == 0);
        Assert.Contains(locked, cell => cell.Slots.Count > 0);
        schedule.FixedCells = locked;
        var generated = await Generate(schedule, roster, groups, priority);

        Assert.All(locked, cell => Assert.Equal(cell.Slots.Select(ExactSlot).Order(),
            generated.Where(slot => slot.EmployeeId == cell.EmployeeId && slot.DayOfMonth == cell.DayOfMonth)
                .Select(ExactSlot).Order()));
        var blocked = unavailable.Concat(new (int EmployeeId, int Day)[] { (1, 4), (2, 13) }).ToHashSet();
        var before = Measure(baseline, schedule, roster, blocked);
        var after = Measure(generated, schedule, roster, blocked);
        output.WriteLine($"{Mode(priority)}: {locked.Length} locked cells ({locked.Count(cell => cell.Slots.Count == 0)} empty); " +
            $"baseline {before}; lock first three days {after}.");
        Assert.Equal(0, before.Uncovered);
        Assert.Equal(0, after.Uncovered);
        Assert.Equal(0, before.RemainingUncovered);
        Assert.Equal(0, after.RemainingUncovered);
        Assert.Equal(0, before.ExcessCoverage);
        Assert.Equal(0, after.ExcessCoverage);
        Assert.Equal(0, before.Unfurnished);
        Assert.Equal(0, after.Unfurnished);
        Assert.Equal(0, before.MinHourDeficit);
        Assert.Equal(0, after.MinHourDeficit);
        Assert.Equal(0, before.Violations);
        Assert.Equal(0, after.Violations);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task AllDayOffLocksReportOnlyTheUnavoidableStaffingGap(bool priority)
    {
        var schedule = Schedule();
        var roster = Roster(priority);
        schedule.FixedCells = roster.Select(employee => new FixedScheduleCell(employee.EmployeeId, 2, [])).ToArray();

        var generated = await Generate(schedule, roster, [], priority);
        Assert.DoesNotContain(generated, slot => slot.DayOfMonth == 2 && slot.EmployeeId.HasValue);
        var result = Measure(generated, schedule, roster, []);
        output.WriteLine($"{Mode(priority)}: all {roster.Length} workers locked off on day 2; {result}.");
        Assert.Equal(DemandPerDay, result.Uncovered);
        Assert.Equal(DemandPerDay, result.Unfurnished);
        Assert.Equal(0, result.RemainingUncovered);
        Assert.Equal(0, result.ExcessCoverage);
        Assert.Equal(0, result.Violations);
    }

    [Theory]
    [InlineData(false, 10, 5)]
    [InlineData(true, 10, 5)]
    [InlineData(false, 180, 2)]
    [InlineData(true, 180, 2)]
    public async Task InfeasibleLockedHoursOrStreakRejectWithAnExplicitLockError(bool priority,
        int maxHours, int maxConsecutiveDays)
    {
        var schedule = Schedule();
        schedule.MaxHoursPerEmpMonth = maxHours;
        schedule.MaxConsecutiveDays = maxConsecutiveDays;
        schedule.FixedCells = Enumerable.Range(1, 3).Select(day =>
            new FixedScheduleCell(1, day, [new ScheduleSlotModel
            {
                ScheduleId = schedule.Id, EmployeeId = 1, DayOfMonth = day, SlotNo = 1,
                FromTime = "09:00", ToTime = "15:00", Status = SlotStatus.ASSIGNED,
            }])).ToArray();

        var error = await Assert.ThrowsAsync<ValidationException>(() => Generate(schedule, Roster(priority), [], priority));
        Assert.Contains("LockedCells", error.Errors.Keys);
        Assert.Contains("Locked assignments exceed schedule limits", error.Message);
    }

    private static ScheduleModel Schedule() => new()
    {
        Id = 1, Year = 2026, Month = 11, PeoplePerShift = Staffing, Shift1Time = "09:00 - 15:00",
        Shift2Time = "15:00 - 22:00", MaxHoursPerEmpMonth = 180, MaxConsecutiveDays = 5,
        MaxFullPerMonth = 4, MaxConsecutiveFull = 2,
    };

    private static ScheduleEmployeeModel[] Roster(bool priority) => Enumerable.Range(1, 15).Select(id =>
        new ScheduleEmployeeModel { EmployeeId = id, IsPriority = priority && id <= 2, MinHoursMonth = 60 + (id % 3 * 12) }).ToArray();

    private static AvailabilityGroupModel Availability(string name, IEnumerable<(int EmployeeId, int Day)> days) => new()
    {
        Year = 2026, Month = 11, Name = name,
        Members = days.GroupBy(item => item.EmployeeId).Select(group => new AvailabilityGroupMemberModel
        {
            EmployeeId = group.Key,
            Days = group.Select(item => new AvailabilityGroupDayModel { DayOfMonth = item.Day, Kind = AvailabilityKind.NONE }).ToArray(),
        }).ToArray(),
    };

    private static Task<IList<ScheduleSlotModel>> Generate(ScheduleModel schedule, ScheduleEmployeeModel[] roster,
        AvailabilityGroupModel[] availability, bool priority)
    {
        var normal = new ScheduleGenerator();
        return priority
            ? new PriorityScheduleGenerator(normal).GenerateAsync(schedule, availability, roster, 6, false, null, default)
            : normal.GenerateAsync(schedule, availability, roster);
    }

    private static (int Id, int Schedule, int Day, int Number, int? Employee, string From, string To, SlotStatus Status) ExactSlot(
        ScheduleSlotModel slot) => (slot.Id, slot.ScheduleId, slot.DayOfMonth, slot.SlotNo, slot.EmployeeId,
        slot.FromTime, slot.ToTime, slot.Status);

    private static string Mode(bool priority) => priority ? "Priority" : "Standard";

    private readonly record struct Metrics(int Covered, int Uncovered, int RemainingUncovered, int ExcessCoverage,
        int Unfurnished, int MinHourDeficit, int Violations);

    private static Metrics Measure(IList<ScheduleSlotModel> slots, ScheduleModel schedule,
        ScheduleEmployeeModel[] roster, HashSet<(int EmployeeId, int Day)> unavailable)
    {
        var assigned = slots.Where(slot => slot.EmployeeId.HasValue).Select(slot =>
            (Employee: slot.EmployeeId!.Value, Day: slot.DayOfMonth, From: Minutes(slot.FromTime), To: Minutes(slot.ToTime))).ToArray();
        var violations = assigned.Count(slot => slot.Day is < 1 or > Days || slot.From < Start || slot.To > End ||
            slot.From >= slot.To || unavailable.Contains((slot.Employee, slot.Day)));

        int covered = 0, uncovered = 0, remainingUncovered = 0, excess = 0, deficit = 0;
        foreach (var day in Enumerable.Range(1, Days))
        {
            var scheduled = assigned.Where(slot => slot.Day == day).ToArray();
            for (var minute = Start; minute < End; minute++)
            {
                var onShift = scheduled.Count(slot => slot.From <= minute && slot.To > minute);
                covered += Math.Min(Staffing, onShift);
                var missing = Math.Max(0, Staffing - onShift);
                uncovered += missing;
                if (day > 3) remainingUncovered += missing;
                excess += Math.Max(0, onShift - Staffing);
            }
        }

        foreach (var employee in roster)
        {
            var work = assigned.Where(slot => slot.Employee == employee.EmployeeId).OrderBy(slot => slot.Day).ThenBy(slot => slot.From).ToArray();
            var minutes = work.Sum(slot => slot.To - slot.From);
            if (minutes > schedule.MaxHoursPerEmpMonth * 60) violations++;
            deficit += Math.Max(0, (employee.MinHoursMonth ?? 0) * 60 - minutes);
            var dates = work.Select(slot => slot.Day).Distinct().ToHashSet();
            var consecutive = 0;
            foreach (var day in Enumerable.Range(1, Days))
            {
                consecutive = dates.Contains(day) ? consecutive + 1 : 0;
                if (consecutive > schedule.MaxConsecutiveDays) violations++;
            }
            for (var i = 1; i < work.Length; i++)
                if (work[i - 1].Day == work[i].Day && work[i - 1].To > work[i].From) violations++;
        }
        var unfurnished = slots.Where(slot => slot.Status == SlotStatus.UNFURNISHED && !slot.EmployeeId.HasValue)
            .Sum(slot => Minutes(slot.ToTime) - Minutes(slot.FromTime));
        return new(covered, uncovered, remainingUncovered, excess, unfurnished, deficit, violations);
    }

    private static int Minutes(string time)
    {
        var split = time.Split(':');
        return int.Parse(split[0], System.Globalization.CultureInfo.InvariantCulture) * 60 +
            int.Parse(split[1], System.Globalization.CultureInfo.InvariantCulture);
    }
}

