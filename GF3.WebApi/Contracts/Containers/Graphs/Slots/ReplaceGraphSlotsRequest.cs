using System.ComponentModel.DataAnnotations;

namespace WebApi.Contracts.Containers.Graphs.Slots;

/// <summary>
/// Request payload used to replace the full slot collection of a graph in one batch.
/// </summary>
public sealed class ReplaceGraphSlotsRequest
{
    // Optional compare-and-swap precondition for a matrix editor saving a persisted draft.
    public string? ExpectedAssignments { get; set; }

    [Required]
    public List<CreateGraphSlotRequest> Slots { get; set; } = [];
}
