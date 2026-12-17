namespace BusinessLogicLayer.Contracts.Models;

/// <summary>A reserved employee/day coordinate and its current assignments. An empty list reserves a day off.</summary>
public sealed record FixedScheduleCell(int EmployeeId, int DayOfMonth, IReadOnlyList<ScheduleSlotModel> Slots);
