using System.ComponentModel.DataAnnotations;

namespace WebApi.Contracts.Containers.Graphs;

public sealed class GenerateGraphFixedCellRequest
{
    [Range(1, int.MaxValue)]
    public int EmployeeId { get; set; }

    [Range(1, 31)]
    public int DayOfMonth { get; set; }

    [Required, MaxLength(4)]
    public List<GenerateGraphFixedIntervalRequest> Intervals { get; set; } = [];
}

public sealed class GenerateGraphFixedIntervalRequest
{
    [Required]
    public string FromTime { get; set; } = string.Empty;

    [Required]
    public string ToTime { get; set; } = string.Empty;
}
