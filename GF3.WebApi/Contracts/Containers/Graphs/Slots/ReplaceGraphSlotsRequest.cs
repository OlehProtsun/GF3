namespace WebApi.Contracts.Containers.Graphs.Slots;

/// <summary>
/// Request payload used to replace the full slot collection of a graph in one batch.
/// </summary>
public sealed class ReplaceGraphSlotsRequest
{
    public string? GenerationReceipt { get; set; }
    // Optional compare-and-swap precondition for a matrix editor saving a persisted draft.
    public string? ExpectedAssignments { get; set; }

    public List<GraphCellLockDto>? ExpectedLockedCells { get; set; }
    public List<GraphCellLockDto>? LockedCells { get; set; }
    public GraphLockNotePatch? NotePatch { get; set; }

    // A lock-only save leaves the slot rows untouched. An empty list explicitly clears assignments.
    public List<CreateGraphSlotRequest>? Slots { get; set; }
}

public sealed record GraphLockNotePatch(string? Expected, string? Value);
