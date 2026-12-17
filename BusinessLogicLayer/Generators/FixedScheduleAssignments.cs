using BusinessLogicLayer.Common;
using BusinessLogicLayer.Contracts.Enums;
using BusinessLogicLayer.Contracts.Models;
using BusinessLogicLayer.Schedule;
using static BusinessLogicLayer.Generators.PriorityScheduleRules;

namespace BusinessLogicLayer.Generators;

internal static class FixedScheduleAssignments
{
    internal static List<Assignment> Seed(ScheduleModel schedule, IEnumerable<int> employeeIds,
        IReadOnlyList<Interval> shifts, int days)
    {
        if (schedule.FixedCells is not { Count: > 0 } cells) return [];
        var roster = employeeIds.ToHashSet();
        var result = new List<Assignment>();
        var keys = new HashSet<(int, int)>();
        foreach (var cell in cells)
        {
            if (!roster.Contains(cell.EmployeeId) || cell.DayOfMonth < 1 || cell.DayOfMonth > days ||
                !keys.Add((cell.EmployeeId, cell.DayOfMonth)))
                throw ValidationException.ForField("LockedCells", "Cell locks must identify distinct employee cells in this schedule.");

            var intervals = new List<Interval>();
            foreach (var slot in cell.Slots)
            {
                if (slot.EmployeeId != cell.EmployeeId || slot.DayOfMonth != cell.DayOfMonth ||
                    !TryReadInterval(slot, out var time) || intervals.Any(time.Overlaps))
                    throw ValidationException.ForField("LockedCells",
                        $"Check the locked intervals for employee {cell.EmployeeId} on day {cell.DayOfMonth}.");

                intervals.Add(time);
                result.Add(new Assignment(cell.DayOfMonth, -1, 0, cell.EmployeeId, time, false, slot));
            }
        }

        foreach (var employee in result.GroupBy(assignment => assignment.EmployeeId))
        {
            var ordered = employee.OrderBy(a => a.Day).ThenBy(a => a.Time.Start).ToArray();
            for (var index = 1; index < ordered.Length; index++)
            {
                var previous = ordered[index - 1];
                var next = ordered[index];
                if (previous.Time.End + previous.Day * 1440 > next.Time.Start + next.Day * 1440)
                    throw ValidationException.ForField("LockedCells",
                        $"Check the locked intervals for employee {employee.Key} on day {next.Day}.");
            }

            var fullDays = employee.GroupBy(assignment => assignment.Day)
                .Where(group => IsFullDay(group, shifts)).Select(group => group.Key).ToArray();
            if (schedule.MaxHoursPerEmpMonth > 0 && employee.Sum(a => a.Time.Minutes) > (long)schedule.MaxHoursPerEmpMonth * 60 ||
                schedule.MaxConsecutiveDays > 0 && LongestRun(employee.Select(a => a.Day)) > schedule.MaxConsecutiveDays ||
                schedule.MaxFullPerMonth > 0 && fullDays.Length > schedule.MaxFullPerMonth ||
                schedule.MaxConsecutiveFull > 0 && LongestRun(fullDays) > schedule.MaxConsecutiveFull)
                throw ValidationException.ForField("LockedCells", $"Locked assignments exceed schedule limits for employee {employee.Key}. Unlock the affected cells or adjust the limits.");
        }
        return result;
    }

    internal static bool IsFullDay(IEnumerable<Assignment> source, IReadOnlyList<Interval> shifts)
    {
        if (shifts.Count < 2) return false;
        var assignments = source.ToArray();
        if (assignments.All(a => a.FixedSlot is null)) return assignments.Length >= 2;

        return assignments.Any(a => a.Time.Contains(new Interval(shifts.Min(s => s.Start), shifts.Max(s => s.End)))) ||
            assignments.Length > 1 && assignments.Select(a => Enumerable.Range(0, shifts.Count)
                .Where(index => a.Time.Overlaps(shifts[index]))
                .OrderByDescending(index => a.Time.Intersect(shifts[index]).Minutes).FirstOrDefault(-1))
                .Where(index => index >= 0).Distinct().Count() >= 2;
    }

    internal static bool TryReadInterval(ScheduleSlotModel slot, out Interval interval)
    {
        interval = default;
        if (!ScheduleMatrixEngine.TryParseTime(slot.FromTime, out var from) ||
            !ScheduleMatrixEngine.TryParseTime(slot.ToTime, out var to)) return false;
        var start = (int)from.TotalMinutes;
        var end = (int)to.TotalMinutes;
        if (from.TotalMinutes != start || to.TotalMinutes != end || start is < 0 or >= 1440 || end is < 0 or > 1440 || start == end)
            return false;
        interval = new Interval(start, end < start ? end + 1440 : end);
        return true;
    }

    internal static IEnumerable<Assignment> DailyCoverage(IEnumerable<Assignment> assignments, int day)
    {
        foreach (var assignment in assignments)
        {
            if (assignment.Day == day) yield return assignment;
            else if (assignment.Day == day - 1 && assignment.Time.End > 1440)
                yield return assignment with { Day = day, Time = new Interval(0, assignment.Time.End - 1440) };
        }
    }

    internal static IEnumerable<Interval> FreeIntervals(Interval window, IReadOnlyList<Assignment> today, int staffing)
    {
        if (window.Minutes <= 0) yield break;
        var points = GetCoverageBreakpoints([window], today).Where(point => point >= window.Start && point <= window.End).ToArray();
        int? from = null;
        for (var index = 0; index + 1 < points.Length; index++)
        {
            var free = today.Count(a => a.Time.Start <= points[index] && a.Time.End >= points[index + 1]) < staffing;
            if (free) from ??= points[index];
            if (from is not null && (!free || index == points.Length - 2))
            {
                yield return new Interval(from.Value, free ? points[index + 1] : points[index]);
                from = null;
            }
        }
    }

    internal static IList<ScheduleSlotModel> BuildOutput(ScheduleModel schedule, IReadOnlyList<Assignment> assignments,
        IReadOnlyList<Interval> shifts, int days)
    {
        var output = new List<ScheduleSlotModel>();
        var demand = Envelopes(shifts);
        var byDay = assignments.ToLookup(a => a.Day);
        for (var day = 1; day <= days; day++)
        {
            var today = byDay[day].ToArray();
            var coverage = DailyCoverage(byDay[day - 1].Concat(today), day).ToArray();
            var numbers = today.Where(a => a.FixedSlot is not null).Select(a => a.FixedSlot!)
                .ToLookup(slot => (slot.FromTime, slot.ToTime));
            var allocated = new Dictionary<(string, string), int>();
            foreach (var assignment in today)
            {
                if (assignment.FixedSlot is { } fixedSlot)
                    output.Add(new ScheduleSlotModel
                    {
                        Id = fixedSlot.Id, ScheduleId = schedule.Id, EmployeeId = fixedSlot.EmployeeId,
                        DayOfMonth = fixedSlot.DayOfMonth, SlotNo = fixedSlot.SlotNo,
                        FromTime = fixedSlot.FromTime, ToTime = fixedSlot.ToTime, Status = fixedSlot.Status
                    });
                else
                    AddSlot(assignment.Time, assignment.EmployeeId);
            }
            foreach (var window in demand)
            for (var staffing = 1; staffing <= schedule.PeoplePerShift; staffing++)
            foreach (var interval in FreeIntervals(window, coverage, staffing))
                AddSlot(interval, null);

            void AddSlot(Interval interval, int? employeeId)
            {
                var key = (Format(interval.Start), Format(interval.End));
                var number = allocated.GetValueOrDefault(key, 0) + 1;
                while (numbers[key].Any(slot => slot.SlotNo == number)) number++;
                allocated[key] = number;
                output.Add(new ScheduleSlotModel
                {
                    ScheduleId = schedule.Id, DayOfMonth = day, SlotNo = number, EmployeeId = employeeId,
                    FromTime = key.Item1, ToTime = key.Item2,
                    Status = employeeId.HasValue ? SlotStatus.ASSIGNED : SlotStatus.UNFURNISHED
                });
            }
        }
        return output;
    }
}
