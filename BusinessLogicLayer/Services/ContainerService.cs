using System.Collections.Concurrent;
using DataAccessLayer.Administration;
using BusinessLogicLayer.Common;
using BusinessLogicLayer.Availability;
using BusinessLogicLayer.Contracts.Enums;
using BusinessLogicLayer.Contracts.Models;
using BusinessLogicLayer.Generators;
using BusinessLogicLayer.Mappers;
using BusinessLogicLayer.Schedule;
using BusinessLogicLayer.Services.Abstractions;
using DataAccessLayer.Repositories.Abstractions;
using Microsoft.EntityFrameworkCore;

namespace BusinessLogicLayer.Services;

/// <summary>
/// Coordinates container CRUD and every nested graph-related operation.
/// This service deliberately keeps read paths tolerant by returning <c>null</c> when the
/// parent container/graph is missing, because the API translates that into a clean 404.
/// Mutation paths are stricter: they throw explicit ownership errors so we never update
/// a graph artifact through the wrong container.
/// </summary>
public class ContainerService : IContainerService
{
    private const string DeleteBlockedMessage = "To delete this container, first delete all graphs that belong to it.";
    private const string DuplicateSlotMessage = "Duplicate slot for the same time/day";
    private const string ReplaceSlotsRejectedMessage = "Could not save schedule slots because the database rejected the slot set.";
    private const int MaxAssignedIntervalsPerEmployeeDay = 4;

    private readonly IContainerRepository _repo;
    private readonly IScheduleRepository _scheduleRepo;
    private readonly ISchedulePresetRepository _schedulePresetRepo;
    private readonly IScheduleSlotRepository _slotRepo;
    private readonly IScheduleEmployeeRepository _employeeRepo;
    private readonly IScheduleCellStyleRepository _cellStyleRepo;
    private readonly IAvailabilityGroupRepository _availabilityGroupRepo;
    private readonly IScheduleGenerator _scheduleGenerator;
    private readonly IEmploymentContractPolicyService? _contractPolicy;
    private readonly IUrlopService? _urlop;
    private readonly DataAccessLayer.Models.DataBaseContext.AppDbContext? _db;

    /// <summary>
    /// Graph generation rewrites a whole slot set. The per-graph semaphore makes sure that two
    /// concurrent generate requests cannot interleave and leave the graph in a partial state.
    /// </summary>
    private static readonly ConcurrentDictionary<int, SemaphoreSlim> GenerateLocks = new();
    private static readonly ConcurrentDictionary<(int Year, int Month), SemaphoreSlim> GenerateMonthLocks = new();

    public ContainerService(
        IContainerRepository repo,
        IScheduleRepository scheduleRepo,
        ISchedulePresetRepository schedulePresetRepo,
        IScheduleSlotRepository slotRepo,
        IScheduleEmployeeRepository employeeRepo,
        IScheduleCellStyleRepository cellStyleRepo,
        IAvailabilityGroupRepository availabilityGroupRepo,
        IScheduleGenerator scheduleGenerator,
        IEmploymentContractPolicyService? contractPolicy = null,
        IUrlopService? urlop = null,
        DataAccessLayer.Models.DataBaseContext.AppDbContext? db = null)
    {
        _repo = repo;
        _scheduleRepo = scheduleRepo;
        _schedulePresetRepo = schedulePresetRepo;
        _slotRepo = slotRepo;
        _employeeRepo = employeeRepo;
        _cellStyleRepo = cellStyleRepo;
        _availabilityGroupRepo = availabilityGroupRepo;
        _scheduleGenerator = scheduleGenerator;
        _contractPolicy = contractPolicy;
        _urlop = urlop;
        _db = db;
    }

    public async Task<ContainerModel?> GetAsync(int id, CancellationToken ct = default)
        => await ServiceMappingHelper.GetMappedAsync(token => _repo.GetByIdAsync(id, token), x => x.ToContract(), ct).ConfigureAwait(false);

    public async Task<List<ContainerModel>> GetAllAsync(CancellationToken ct = default)
        => await ServiceMappingHelper.GetMappedListAsync(_repo.GetSummariesAsync, x => x.ToContract(), ct).ConfigureAwait(false);

    public async Task<ContainerModel> CreateAsync(ContainerModel entity, CancellationToken ct = default)
    {
        await ValidateContainerAsync(entity, excludeId: null, ct).ConfigureAwait(false);
        return await ServiceMappingHelper.CreateMappedAsync(entity.ToDal(), _repo.AddAsync, x => x.ToContract(), ct).ConfigureAwait(false);
    }

    public async Task UpdateAsync(ContainerModel entity, CancellationToken ct = default)
    {
        await ValidateContainerAsync(entity, entity.Id, ct).ConfigureAwait(false);
        await _repo.UpdateAsync(entity.ToDal(), ct).ConfigureAwait(false);
    }

    public async Task DeleteAsync(int id, CancellationToken ct = default)
    {
        var result = await TryDeleteAsync(id, ct).ConfigureAwait(false);
        if (!result.Succeeded)
        {
            throw new ValidationException(result.Message ?? DeleteBlockedMessage, result.Errors);
        }
    }

    public async Task<DeleteOperationResult> TryDeleteAsync(int id, CancellationToken ct = default)
    {
        if (await _repo.HasScheduleReferencesAsync(id, ct).ConfigureAwait(false))
        {
            return DeleteOperationResult.Failure(DeleteBlockedMessage);
        }

        await _repo.DeleteAsync(id, ct).ConfigureAwait(false);
        return DeleteOperationResult.Success();
    }

    public async Task<List<ContainerModel>> GetByValueAsync(string value, CancellationToken ct = default)
        => await ServiceMappingHelper.GetMappedListAsync(token => _repo.GetSummariesByValueAsync(value, token), x => x.ToContract(), ct).ConfigureAwait(false);

    public async Task<List<ScheduleModel>?> GetGraphsAsync(int containerId, CancellationToken ct = default)
    {
        var readCt = ServiceMappingHelper.NormalizeReadCancellationToken(ct);
        if (await TryGetContainerAsync(containerId, readCt).ConfigureAwait(false) is null)
        {
            return null;
        }

        return (await _scheduleRepo.GetByContainerAsync(containerId, null, readCt).ConfigureAwait(false))
            .Select(x => x.ToContract())
            .ToList();
    }

    public async Task<ScheduleModel?> GetGraphByIdAsync(int containerId, int graphId, CancellationToken ct = default)
    {
        var readCt = ServiceMappingHelper.NormalizeReadCancellationToken(ct);
        var graph = await TryGetOwnedGraphAsync(containerId, graphId, readCt).ConfigureAwait(false);
        return graph?.ToContract();
    }

    public async Task<List<ScheduleModel>> GetPublishedGraphsForEmployeeAsync(int employeeId, CancellationToken ct = default)
    {
        if (employeeId <= 0)
        {
            throw ValidationException.ForField(nameof(employeeId), "Employee is required.");
        }

        return (await _scheduleRepo
                .GetPublishedForEmployeeAsync(employeeId, ServiceMappingHelper.NormalizeReadCancellationToken(ct))
                .ConfigureAwait(false))
            .Select(x => x.ToContract())
            .ToList();
    }

    public async Task<ScheduleModel> CreateGraphAsync(int containerId, ScheduleModel model, CancellationToken ct = default)
    {
        await EnsureContainerExistsAsync(containerId, ct).ConfigureAwait(false);

        model.ContainerId = containerId;
        var created = await _scheduleRepo.AddAsync(model.ToDal(), ct).ConfigureAwait(false);
        return created.ToContract();
    }

    public async Task UpdateGraphAsync(int containerId, int graphId, ScheduleModel model, CancellationToken ct = default)
    {
        await using var transaction = await BeginAssignmentTransactionAsync(ct);
        var existing = await EnsureGraphOwnershipAsync(containerId, graphId, ct).ConfigureAwait(false);

        if (existing.ShopId != model.ShopId || existing.Year != model.Year || existing.Month != model.Month)
        {
            await EnsureNoPendingCorrectionsAsync(graphId, ct);
            await EnsureUrlopAssignmentsAsync(model.ShopId, model.Year, model.Month, await LoadGraphSlotsAsync(graphId, ct), ct);
        }

        if (_db is not null)
        {
            var structuralChange = existing.ShopId != model.ShopId || existing.Year != model.Year || existing.Month != model.Month;
            if (structuralChange || !string.Equals(existing.Note, model.Note, StringComparison.Ordinal))
            {
                var locks = await _db.ScheduleCellLocks.AsNoTracking().Where(cell => cell.ScheduleId == graphId).ToListAsync(ct);
                if (locks.Count > 0 && (structuralChange || HasChangedProtectedText(existing.Note, model.Note,
                        locks.Select(cell => (cell.EmployeeId, cell.DayOfMonth)).ToHashSet())))
                    throw new ValidationException("Unlock the affected schedule cells first.");
                var pending = await _db.ShiftCorrectionRequests.AsNoTracking().Where(request =>
                    request.ScheduleId == graphId && request.Status == DataAccessLayer.Models.Enums.ShiftCorrectionStatus.Pending)
                    .Select(request => new { request.EmployeeId, request.DayOfMonth }).ToListAsync(ct);
                if (pending.Count > 0 && HasChangedProtectedText(existing.Note, model.Note,
                        pending.Select(cell => (cell.EmployeeId, cell.DayOfMonth)).ToHashSet()))
                    throw new ValidationException("Resolve the pending correction first.");
            }
        }

        model.Id = graphId;
        model.ContainerId = containerId;
        var updated = model.ToDal();
        updated.AcceptedManualShiftHighlightColor = existing.AcceptedManualShiftHighlightColor;
        updated.AcceptedSwapHighlightColor = existing.AcceptedSwapHighlightColor;
        await _scheduleRepo.UpdateAsync(updated, ct).ConfigureAwait(false);
        if (transaction is not null) await transaction.CommitAsync(ct);
    }

    public async Task<int> UpdateGraphPublicationAsync(
        int containerId,
        SchedulePublicationStatus publicationStatus,
        bool? allowSwap,
        CancellationToken ct = default)
    {
        await EnsureContainerExistsAsync(containerId, ct).ConfigureAwait(false);
        return await _scheduleRepo
            .UpdatePublicationByContainerAsync(containerId, publicationStatus.ToDal(), allowSwap, ct)
            .ConfigureAwait(false);
    }

    public async Task DeleteGraphAsync(int containerId, int graphId, CancellationToken ct = default)
    {
        await EnsureGraphOwnershipAsync(containerId, graphId, ct).ConfigureAwait(false);
        await _scheduleRepo.DeleteAsync(graphId, ct).ConfigureAwait(false);
    }

    public async Task<List<SchedulePresetModel>?> GetSchedulePresetsAsync(int containerId, CancellationToken ct = default)
    {
        var readCt = ServiceMappingHelper.NormalizeReadCancellationToken(ct);
        if (await TryGetContainerAsync(containerId, readCt).ConfigureAwait(false) is null)
        {
            return null;
        }

        return (await _schedulePresetRepo.GetAllAsync(readCt).ConfigureAwait(false))
            .Select(x => x.ToContract())
            .ToList();
    }

    public async Task<SchedulePresetModel> CreateSchedulePresetAsync(int containerId, SchedulePresetModel model, CancellationToken ct = default)
    {
        await EnsureContainerExistsAsync(containerId, ct).ConfigureAwait(false);

        NormalizeSchedulePresetModel(model, containerId);
        await EnsureSchedulePresetNameIsUniqueAsync(containerId, model.Name, ct).ConfigureAwait(false);

        var created = await _schedulePresetRepo.AddAsync(model.ToDal(), ct).ConfigureAwait(false);
        return created.ToContract();
    }

    public async Task<GenerateGraphResult> GenerateGraphAsync(
        int containerId,
        int graphId,
        bool overwrite,
        bool dryRun,
        IProgress<int>? progress,
        CancellationToken ct = default)
    {
        return await ExecuteUnderGraphGenerationLockAsync(
            graphId,
            ct,
            async lockToken =>
            {
                var graph = await EnsureGraphOwnershipAsync(containerId, graphId, lockToken).ConfigureAwait(false);
                SemaphoreSlim? monthLock = null;
                if (!dryRun)
                {
                    // Other graphs supply availability constraints. Serialize their reload through
                    // persistence so another writer cannot generate from the same stale snapshot.
                    while (true)
                    {
                        var month = (graph.Year, graph.Month);
                        var candidate = GenerateMonthLocks.GetOrAdd(month, _ => new SemaphoreSlim(1, 1));
                        await candidate.WaitAsync(lockToken).ConfigureAwait(false);
                        try
                        {
                            graph = await EnsureGraphOwnershipAsync(containerId, graphId, lockToken).ConfigureAwait(false);
                            if ((graph.Year, graph.Month) == month)
                            {
                                monthLock = candidate;
                                break;
                            }
                        }
                        finally
                        {
                            if (monthLock is null) candidate.Release();
                        }
                    }
                }

                try
                {
                    var schedule = graph.ToContract();
                    await EnsureNoPendingCorrectionsAsync(graphId, lockToken);
                    schedule.FixedCells = await LoadFixedCellsAsync(graphId, lockToken);
                    var employees = await LoadGraphEmployeesAsync(graphId, lockToken).ConfigureAwait(false);
                    var generatedSlots = await GenerateSlotsAsync(schedule, employees, progress, lockToken).ConfigureAwait(false);

                    var writtenSlotsCount = dryRun
                        ? 0
                        : await ReplaceGeneratedSlotsAsync(schedule, generatedSlots, overwrite, lockToken).ConfigureAwait(false);

                    return new GenerateGraphResult
                    {
                        ContainerId = containerId,
                        GraphId = graphId,
                        GeneratedSlotsCount = generatedSlots.Count,
                        WrittenSlotsCount = writtenSlotsCount,
                        Slots = generatedSlots
                    };
                }
                finally
                {
                    monthLock?.Release();
                }
            }).ConfigureAwait(false);
    }

    public async Task<GenerateGraphResult> GenerateGraphPreviewAsync(
        int containerId,
        ScheduleModel model,
        IEnumerable<ScheduleEmployeeModel> employees,
        IProgress<int>? progress,
        CancellationToken ct = default)
    {
        ArgumentNullException.ThrowIfNull(model);
        ArgumentNullException.ThrowIfNull(employees);

        await EnsureContainerExistsAsync(containerId, ct).ConfigureAwait(false);

        model.ContainerId = containerId;
        var employeeList = NormalizePreviewEmployees(employees);
        IReadOnlyList<FixedScheduleCell> persistedFixed = [];
        if (model.Id > 0 && _db is not null)
        {
            var persisted = await EnsureGraphOwnershipAsync(containerId, model.Id, ct);
            await EnsureNoPendingCorrectionsAsync(model.Id, ct);
            persistedFixed = await LoadFixedCellsAsync(model.Id, ct);
            if (persistedFixed.Count > 0 && (model.Year != persisted.Year || model.Month != persisted.Month || model.ShopId != persisted.ShopId))
                throw new ValidationException("Unlock the affected schedule cells first.");
        }
        var expected = model.ExpectedLockCoordinates;
        if (expected is not null && (expected.Count != persistedFixed.Count ||
            !expected.ToHashSet().SetEquals(persistedFixed.Select(cell => (cell.EmployeeId, cell.DayOfMonth)))))
            throw new ValidationException("Cell locks or assignments changed. Refresh and generate again.");
        if (model.FixedCells is { } draft && expected is not null)
        {
            var persistedByKey = persistedFixed.ToDictionary(cell => (cell.EmployeeId, cell.DayOfMonth));
            var newEmployees = draft.Select(cell => cell.EmployeeId).Distinct().ToArray();
            if (_db is not null && await _db.Employees.CountAsync(employee => newEmployees.Contains(employee.Id), ct) != newEmployees.Length)
                throw new ValidationException("Cell locks must identify distinct employee cells in this schedule.");
            model.FixedCells = draft.Select(cell =>
            {
                if (!persistedByKey.TryGetValue((cell.EmployeeId, cell.DayOfMonth), out var authoritative)) return cell;
                if (!FixedIntervalContent(cell).SequenceEqual(FixedIntervalContent(authoritative)))
                    throw new ValidationException("Cell locks or assignments changed. Refresh and generate again.");
                return authoritative;
            }).ToArray();
        }
        else
        {
            model.FixedCells = persistedFixed;
        }

        var generatedSlots = await GenerateSlotsAsync(model, employeeList, progress, ct).ConfigureAwait(false);
        if (model.Id > 0)
        {
            await EnsureNoPendingCorrectionsAsync(model.Id, ct);
            await VerifyFixedCellsAsync(model.Id, persistedFixed, ct);
        }

        return new GenerateGraphResult
        {
            ContainerId = containerId,
            GraphId = model.Id,
            GeneratedSlotsCount = generatedSlots.Count,
            WrittenSlotsCount = 0,
            Slots = generatedSlots
        };
    }

    public async Task<List<ScheduleSlotModel>?> GetGraphSlotsAsync(int containerId, int graphId, CancellationToken ct = default)
    {
        var readCt = ServiceMappingHelper.NormalizeReadCancellationToken(ct);
        if (await TryGetOwnedGraphAsync(containerId, graphId, readCt).ConfigureAwait(false) is null)
        {
            return null;
        }

        return await LoadGraphSlotsAsync(graphId, readCt).ConfigureAwait(false);
    }

    public async Task ReplaceGraphSlotsAsync(int containerId, int graphId, IEnumerable<ScheduleSlotModel> slots, CancellationToken ct = default)
    {
        ArgumentNullException.ThrowIfNull(slots);

        await using var transaction = await BeginAssignmentTransactionAsync(ct);
        var graph = await EnsureGraphOwnershipAsync(containerId, graphId, ct).ConfigureAwait(false);

        var normalizedSlots = NormalizeReplacementSlots(slots, graphId);
        await EnsureUrlopAssignmentsAsync(graph.ShopId, graph.Year, graph.Month, normalizedSlots, ct);

        try
        {
            await _slotRepo
                .ReplaceForScheduleAsync(graphId, normalizedSlots.Select(slot => slot.ToDal()), overwrite: true, ct)
                .ConfigureAwait(false);
            if (transaction is not null) await transaction.CommitAsync(ct);
        }
        catch (DbUpdateException)
        {
            throw new ValidationException(ReplaceSlotsRejectedMessage);
        }
    }

    public async Task<ScheduleSlotModel> CreateGraphSlotAsync(int containerId, int graphId, ScheduleSlotModel model, CancellationToken ct = default)
    {
        await using var transaction = await BeginAssignmentTransactionAsync(ct);
        var graph = await EnsureGraphOwnershipAsync(containerId, graphId, ct).ConfigureAwait(false);
        if (model.EmployeeId is > 0) await EnsureNoPendingCorrectionsAsync(graphId, ct, model.EmployeeId, model.DayOfMonth);
        await EnsureUrlopAssignmentsAsync(graph.ShopId, graph.Year, graph.Month, [model], ct);

        await EnsureNoCellLocksAsync(graphId, ct, model.EmployeeId, model.DayOfMonth);
        model.ScheduleId = graphId;
        var beforeAssignments = _db is null ? null : await ScheduleModificationAudit.ReadAsync(_db, [graphId], ct);
        var result = await CreateGraphSlotCoreAsync(model, ct).ConfigureAwait(false);
        if (beforeAssignments is not null)
            await ScheduleModificationAudit.RecordAsync(_db!, [graphId], beforeAssignments, false, "manager", ct);
        if (transaction is not null) await transaction.CommitAsync(ct);
        return result;
    }

    public async Task UpdateGraphSlotAsync(int containerId, int graphId, int slotId, ScheduleSlotModel model, CancellationToken ct = default)
    {
        await using var transaction = await BeginAssignmentTransactionAsync(ct);
        var graph = await EnsureGraphOwnershipAsync(containerId, graphId, ct).ConfigureAwait(false);
        await EnsureUrlopAssignmentsAsync(graph.ShopId, graph.Year, graph.Month, [model], ct);
        await EnsureSlotBelongsToGraphAsync(graphId, slotId, ct).ConfigureAwait(false);
        await EnsureSlotCorrectionIsNotPendingAsync(graphId, slotId, ct);
        if (model.EmployeeId is > 0) await EnsureNoPendingCorrectionsAsync(graphId, ct, model.EmployeeId, model.DayOfMonth);
        await EnsureNoCellLocksAsync(graphId, ct, model.EmployeeId, model.DayOfMonth);

        model.Id = slotId;
        model.ScheduleId = graphId;
        var beforeAssignments = _db is null ? null : await ScheduleModificationAudit.ReadAsync(_db, [graphId], ct);
        await UpdateGraphSlotCoreAsync(model, ct).ConfigureAwait(false);
        if (beforeAssignments is not null)
            await ScheduleModificationAudit.RecordAsync(_db!, [graphId], beforeAssignments, false, "manager", ct);
        if (transaction is not null) await transaction.CommitAsync(ct);
    }

    public async Task DeleteGraphSlotAsync(int containerId, int graphId, int slotId, CancellationToken ct = default)
    {
        await EnsureGraphOwnershipAsync(containerId, graphId, ct).ConfigureAwait(false);
        await using var transaction = await BeginAssignmentTransactionAsync(ct);
        await EnsureSlotBelongsToGraphAsync(graphId, slotId, ct).ConfigureAwait(false);
        await EnsureSlotCorrectionIsNotPendingAsync(graphId, slotId, ct);
        var beforeAssignments = _db is null ? null : await ScheduleModificationAudit.ReadAsync(_db, [graphId], ct);
        await _slotRepo.DeleteAsync(slotId, ct).ConfigureAwait(false);
        if (beforeAssignments is not null)
            await ScheduleModificationAudit.RecordAsync(_db!, [graphId], beforeAssignments, false, "manager", ct);
        if (transaction is not null) await transaction.CommitAsync(ct);
    }

    public async Task<List<ScheduleEmployeeModel>?> GetGraphEmployeesAsync(int containerId, int graphId, CancellationToken ct = default)
    {
        var readCt = ServiceMappingHelper.NormalizeReadCancellationToken(ct);
        if (await TryGetOwnedGraphAsync(containerId, graphId, readCt).ConfigureAwait(false) is null)
        {
            return null;
        }

        return await LoadGraphEmployeesAsync(graphId, readCt).ConfigureAwait(false);
    }

    public async Task<ScheduleEmployeeModel> AddGraphEmployeeAsync(int containerId, int graphId, ScheduleEmployeeModel model, CancellationToken ct = default)
    {
        await EnsureGraphOwnershipAsync(containerId, graphId, ct).ConfigureAwait(false);
        await EnsureGraphEmployeeIsUniqueAsync(graphId, model.EmployeeId, excludeGraphEmployeeId: null, ct).ConfigureAwait(false);

        model.ScheduleId = graphId;
        var created = await _employeeRepo.AddAsync(model.ToDal(), ct).ConfigureAwait(false);
        return created.ToContract();
    }

    public async Task UpdateGraphEmployeeAsync(int containerId, int graphId, int graphEmployeeId, ScheduleEmployeeModel model, CancellationToken ct = default)
    {
        await using var transaction = await BeginAssignmentTransactionAsync(ct);
        await EnsureGraphOwnershipAsync(containerId, graphId, ct).ConfigureAwait(false);
        await EnsureGraphEmployeeBelongsToGraphAsync(graphId, graphEmployeeId, ct).ConfigureAwait(false);
        var existingEmployee = await _employeeRepo.GetByIdAsync(graphEmployeeId, ct);
        if (existingEmployee is not null && existingEmployee.EmployeeId != model.EmployeeId)
        {
            await EnsureNoPendingCorrectionsAsync(graphId, ct, existingEmployee.EmployeeId);
            await EnsureNoCellLocksAsync(graphId, ct, existingEmployee.EmployeeId);
        }
        await EnsureGraphEmployeeIsUniqueAsync(graphId, model.EmployeeId, graphEmployeeId, ct).ConfigureAwait(false);

        model.Id = graphEmployeeId;
        model.ScheduleId = graphId;
        await _employeeRepo.UpdateAsync(model.ToDal(), ct).ConfigureAwait(false);
        if (transaction is not null) await transaction.CommitAsync(ct);
    }

    public async Task RemoveGraphEmployeeAsync(int containerId, int graphId, int graphEmployeeId, CancellationToken ct = default)
    {
        await EnsureGraphOwnershipAsync(containerId, graphId, ct).ConfigureAwait(false);
        await using var transaction = await BeginAssignmentTransactionAsync(ct);
        await EnsureGraphEmployeeBelongsToGraphAsync(graphId, graphEmployeeId, ct).ConfigureAwait(false);
        var employee = await _employeeRepo.GetByIdAsync(graphEmployeeId, ct).ConfigureAwait(false);
        if (employee is not null)
        {
            await EnsureNoPendingCorrectionsAsync(graphId, ct, employee.EmployeeId);
            await EnsureNoCellLocksAsync(graphId, ct, employee.EmployeeId);
        }
        var beforeAssignments = _db is null ? null : await ScheduleModificationAudit.ReadAsync(_db, [graphId], ct);
        await _employeeRepo.DeleteAsync(graphEmployeeId, ct).ConfigureAwait(false);
        if (beforeAssignments is not null)
            await ScheduleModificationAudit.RecordAsync(_db!, [graphId], beforeAssignments, false, "manager", ct);
        if (transaction is not null) await transaction.CommitAsync(ct);
    }

    public async Task<List<ScheduleCellStyleModel>?> GetGraphCellStylesAsync(int containerId, int graphId, CancellationToken ct = default)
    {
        var readCt = ServiceMappingHelper.NormalizeReadCancellationToken(ct);
        if (await TryGetOwnedGraphAsync(containerId, graphId, readCt).ConfigureAwait(false) is null)
        {
            return null;
        }

        return await LoadGraphCellStylesAsync(graphId, readCt).ConfigureAwait(false);
    }

    public async Task<ScheduleCellStyleModel> UpsertGraphCellStyleAsync(int containerId, int graphId, ScheduleCellStyleModel model, CancellationToken ct = default)
    {
        await using var transaction = await BeginAssignmentTransactionAsync(ct);
        await EnsureGraphOwnershipAsync(containerId, graphId, ct).ConfigureAwait(false);
        await EnsureNoCellLocksAsync(graphId, ct, model.EmployeeId, model.DayOfMonth);
        await EnsureNoPendingCorrectionsAsync(graphId, ct, model.EmployeeId, model.DayOfMonth);

        var existing = await _cellStyleRepo
            .GetByScheduleCellAsync(graphId, model.DayOfMonth, model.EmployeeId, ct)
            .ConfigureAwait(false);

        if (existing is null)
        {
            model.ScheduleId = graphId;
            var created = await _cellStyleRepo.AddAsync(model.ToDal(), ct).ConfigureAwait(false);
            if (transaction is not null) await transaction.CommitAsync(ct);
            return created.ToContract();
        }

        existing.BackgroundColorArgb = model.BackgroundColorArgb;
        existing.TextColorArgb = model.TextColorArgb;

        await _cellStyleRepo.UpdateAsync(existing, ct).ConfigureAwait(false);
        if (transaction is not null) await transaction.CommitAsync(ct);
        return existing.ToContract();
    }

    public async Task<bool> ApplyGraphCellStyleBatchAsync(
        int containerId, int graphId, IReadOnlyList<GraphCellStyleFieldPatchModel> changes, CancellationToken ct = default)
    {
        await EnsureGraphOwnershipAsync(containerId, graphId, ct).ConfigureAwait(false);
        var keys = new HashSet<(int EmployeeId, int DayOfMonth)>();
        foreach (var change in changes)
        {
            if (change.EmployeeId <= 0 || change.DayOfMonth is < 1 or > 31 ||
                !change.ChangeBackgroundColor && !change.ChangeTextColor || !keys.Add((change.EmployeeId, change.DayOfMonth)))
                throw ValidationException.ForField(nameof(changes), "Each valid cell must appear once and change at least one color.");
        }

        var patches = changes.Select(change => new DataAccessLayer.Models.ScheduleCellStyleFieldPatchModel(
            change.EmployeeId, change.DayOfMonth, change.ChangeBackgroundColor, change.ExpectedBackgroundColorArgb,
            change.BackgroundColorArgb, change.ChangeTextColor, change.ExpectedTextColorArgb, change.TextColorArgb)).ToArray();
        return await _cellStyleRepo.ApplyFieldPatchesIfUnchangedAsync(graphId, patches, ct).ConfigureAwait(false);
    }

    public async Task DeleteGraphCellStyleAsync(int containerId, int graphId, int styleId, CancellationToken ct = default)
    {
        await using var transaction = await BeginAssignmentTransactionAsync(ct);
        await EnsureGraphOwnershipAsync(containerId, graphId, ct).ConfigureAwait(false);
        await EnsureCellStyleBelongsToGraphAsync(graphId, styleId, ct).ConfigureAwait(false);
        await _cellStyleRepo.DeleteAsync(styleId, ct).ConfigureAwait(false);
        if (transaction is not null) await transaction.CommitAsync(ct);
    }

    private async Task EnsureContainerExistsAsync(int containerId, CancellationToken ct)
    {
        if (await _repo.GetByIdAsync(containerId, ct).ConfigureAwait(false) is null)
        {
            throw new KeyNotFoundException($"Container with id {containerId} was not found.");
        }
    }

    private async Task ValidateContainerAsync(ContainerModel entity, int? excludeId, CancellationToken ct)
    {
        entity.Name = (entity.Name ?? string.Empty).Trim();
        entity.Note = string.IsNullOrWhiteSpace(entity.Note) ? null : entity.Note.Trim();

        if (string.IsNullOrWhiteSpace(entity.Name))
        {
            throw ValidationException.ForField(nameof(ContainerModel.Name), "Container name is required.");
        }

        if (await _repo.ExistsByNameAsync(entity.Name, excludeId, ct).ConfigureAwait(false))
        {
            throw ValidationException.ForField(nameof(ContainerModel.Name), "A container with the same name already exists.");
        }
    }

    private static void NormalizeSchedulePresetModel(SchedulePresetModel model, int containerId)
    {
        model.ContainerId = containerId;
        model.Name = model.Name.Trim();
        model.ScheduleName = model.ScheduleName.Trim();
        model.Employees = model.Employees
            .Where(x => x.EmployeeId > 0)
            .GroupBy(x => x.EmployeeId)
            .Select(x => x.Last())
            .ToList();
    }

    private async Task EnsureSchedulePresetNameIsUniqueAsync(int containerId, string presetName, CancellationToken ct)
    {
        if (await _schedulePresetRepo.ExistsByNameAsync(containerId, presetName, null, ct).ConfigureAwait(false))
        {
            throw ValidationException.ForField(
                nameof(SchedulePresetModel.Name),
                "A preset with this name already exists in the current container.");
        }
    }

    private async Task<List<ScheduleEmployeeModel>> LoadGraphEmployeesAsync(int graphId, CancellationToken ct)
    {
        return (await _employeeRepo.GetByScheduleAsync(graphId, ct).ConfigureAwait(false))
            .Select(x => x.ToContract())
            .OrderBy(x => x.DisplayOrder)
            .ThenBy(x => x.Employee?.FirstName ?? string.Empty)
            .ThenBy(x => x.Employee?.LastName ?? string.Empty)
            .ThenBy(x => x.EmployeeId)
            .ToList();
    }

    private async Task<List<ScheduleSlotModel>> LoadGraphSlotsAsync(int graphId, CancellationToken ct)
        => (await _slotRepo.GetByScheduleAsync(graphId, ct).ConfigureAwait(false))
            .Select(x => x.ToContract())
            .ToList();

    private async Task<List<ScheduleCellStyleModel>> LoadGraphCellStylesAsync(int graphId, CancellationToken ct)
        => (await _cellStyleRepo.GetByScheduleAsync(graphId, ct).ConfigureAwait(false))
            .Select(x => x.ToContract())
            .ToList();

    private static List<ScheduleEmployeeModel> NormalizePreviewEmployees(IEnumerable<ScheduleEmployeeModel> employees)
    {
        return employees
            .Where(x => x.EmployeeId > 0)
            .GroupBy(x => x.EmployeeId)
            .Select(group => group
                .OrderBy(x => x.DisplayOrder)
                .ThenBy(x => x.Id)
                .First())
            .ToList();
    }

    private async Task<List<AvailabilityGroupModel>> LoadAvailabilityGroupsAsync(
        ScheduleModel schedule,
        IEnumerable<ScheduleEmployeeModel> employees,
        CancellationToken ct)
    {
        var availabilities = new List<AvailabilityGroupModel>();

        if (schedule.AvailabilityGroupId is int availabilityGroupId && availabilityGroupId > 0)
        {
            var group = await _availabilityGroupRepo.GetFullByIdAsync(availabilityGroupId, ct).ConfigureAwait(false)
                ?? throw new KeyNotFoundException($"Availability group with id {availabilityGroupId} was not found.");

            availabilities.Add(group.ToContract());
        }

        if (_contractPolicy is not null)
        {
            var automaticIds = await _contractPolicy.GetAutomaticAvailabilityEmployeeIdsAsync(
                employees.Select(x => x.EmployeeId).Distinct().ToArray(), ct).ConfigureAwait(false);
            if (automaticIds.Count > 0)
            {
                foreach (var group in availabilities)
                foreach (var member in group.Members.Where(x => automaticIds.Contains(x.EmployeeId)))
                    member.Days = new List<AvailabilityGroupDayModel>();
                availabilities.Add(EmploymentWeekdayAvailabilityBuilder.Build(schedule.Year, schedule.Month, automaticIds, _contractPolicy));
            }
        }

        var otherSchedules = await _scheduleRepo
            .GetByMonthWithSlotsAsync(
                schedule.Year,
                schedule.Month,
                schedule.Id > 0 ? schedule.Id : null,
                ct)
            .ConfigureAwait(false);
        var otherSlots = otherSchedules.SelectMany(otherSchedule => otherSchedule.Slots).Select(slot => slot.ToContract());
        if (schedule.FixedCells is { Count: > 0 })
        {
            var otherAssignments = otherSlots.Where(slot => slot.EmployeeId is > 0).ToLookup(slot => slot.EmployeeId);
            foreach (var fixedSlot in schedule.FixedCells.SelectMany(cell => cell.Slots))
            {
                if (FixedScheduleAssignments.TryReadInterval(fixedSlot, out var interval) &&
                    otherAssignments[fixedSlot.EmployeeId].Any(slot =>
                    {
                        if (Math.Abs(slot.DayOfMonth - fixedSlot.DayOfMonth) > 1 ||
                            !FixedScheduleAssignments.TryReadInterval(slot, out var other)) return false;
                        var offset = (slot.DayOfMonth - fixedSlot.DayOfMonth) * 1440;
                        return new PriorityScheduleRules.Interval(other.Start + offset, other.End + offset).Overlaps(interval);
                    }))
                    throw new ValidationException($"Locked cell for employee {fixedSlot.EmployeeId} on day {fixedSlot.DayOfMonth} overlaps work in another schedule.");
            }
        }
        var savedScheduleConstraint = ExternalScheduleAvailabilityBuilder.Build(
            schedule,
            otherSlots,
            employees.Select(employee => employee.EmployeeId));

        if (savedScheduleConstraint is not null)
        {
            availabilities.Add(savedScheduleConstraint);
        }

        if (_urlop is not null)
        {
            var from = new DateOnly(schedule.Year, schedule.Month, 1);
            var roster = employees.Select(x => x.EmployeeId).ToHashSet();
            var approved = await _urlop.GetApprovedDaysAsync(from, from.AddDays(DateTime.DaysInMonth(schedule.Year, schedule.Month) - 1), schedule.ShopId, ct);
            var members = approved.Where(x => roster.Contains(x.EmployeeId)).GroupBy(x => x.EmployeeId)
                .Select(group => new AvailabilityGroupMemberModel
                {
                    EmployeeId = group.Key,
                    Days = group.Select(x => new AvailabilityGroupDayModel
                    {
                        DayOfMonth = x.Date.Day, Kind = AvailabilityKind.NONE, IntervalStr = null
                    }).ToList()
                }).ToList();
            if (members.Count > 0) availabilities.Add(new AvailabilityGroupModel
            {
                Id = 0, Name = "Approved vacations", Year = schedule.Year, Month = schedule.Month,
                IsEmploymentCalendar = true, Members = members
            });
        }

        return availabilities;
    }

    private async Task<List<ScheduleSlotModel>> GenerateSlotsAsync(
        ScheduleModel schedule,
        IEnumerable<ScheduleEmployeeModel> employees,
        IProgress<int>? progress,
        CancellationToken ct)
    {
        var employeeList = employees.ToList();
        if (schedule.FixedCells is { Count: > 0 })
        {
            PriorityScheduleRules.ParseShifts(schedule);
            await EnsureUrlopAssignmentsAsync(schedule.ShopId, schedule.Year, schedule.Month,
                schedule.FixedCells.SelectMany(cell => cell.Slots), ct);
        }
        var availabilities = await LoadAvailabilityGroupsAsync(schedule, employeeList, ct).ConfigureAwait(false);

        var slots = (await _scheduleGenerator
            .GenerateAsync(schedule, availabilities, employeeList, progress, ct)
            .ConfigureAwait(false))
            .Select(slot =>
            {
                slot.ScheduleId = schedule.Id;
                slot.Id = 0;
                return slot;
            })
            .ToList();
        await EnsureUrlopAssignmentsAsync(schedule.ShopId, schedule.Year, schedule.Month, slots, ct);
        return slots;
    }

    private async Task EnsureSlotCorrectionIsNotPendingAsync(int graphId, int slotId, CancellationToken ct)
    {
        if (_db is null) return;
        var slot = await _slotRepo.GetByIdAsync(slotId, ct).ConfigureAwait(false);
        if (slot?.EmployeeId is > 0)
        {
            await EnsureNoPendingCorrectionsAsync(graphId, ct, slot.EmployeeId, slot.DayOfMonth);
            await EnsureNoCellLocksAsync(graphId, ct, slot.EmployeeId, slot.DayOfMonth);
        }
    }

    private async Task EnsureNoCellLocksAsync(int graphId, CancellationToken ct, int? employeeId, int? dayOfMonth = null)
    {
        if (_db is not null && employeeId is > 0 && await _db.ScheduleCellLocks.AnyAsync(cell =>
                cell.ScheduleId == graphId && cell.EmployeeId == employeeId &&
                (dayOfMonth == null || cell.DayOfMonth == dayOfMonth), ct))
            throw new ValidationException("Unlock the affected schedule cells first.");
    }

    private static bool HasChangedProtectedText(string? before, string? after, HashSet<(int, int)> keys)
    {
        return !Export.GraphNoteExportMetadataParser.Parse(before).TextCells
            .Where(cell => keys.Contains((cell.EmployeeId, cell.DayOfMonth))).OrderBy(cell => (cell.EmployeeId, cell.DayOfMonth))
            .SequenceEqual(Export.GraphNoteExportMetadataParser.Parse(after).TextCells
                .Where(cell => keys.Contains((cell.EmployeeId, cell.DayOfMonth))).OrderBy(cell => (cell.EmployeeId, cell.DayOfMonth)));
    }

    private async Task EnsureNoPendingCorrectionsAsync(int graphId, CancellationToken ct, int? employeeId = null, int? dayOfMonth = null)
    {
        if (_db is not null && await _db.ShiftCorrectionRequests.AnyAsync(request => request.ScheduleId == graphId &&
            request.Status == DataAccessLayer.Models.Enums.ShiftCorrectionStatus.Pending &&
            (employeeId == null || request.EmployeeId == employeeId) &&
            (dayOfMonth == null || request.DayOfMonth == dayOfMonth), ct))
            throw new ValidationException("Resolve the pending correction first.");
    }

    private Task EnsureUrlopAssignmentsAsync(int shopId, int year, int month, IEnumerable<ScheduleSlotModel> slots, CancellationToken ct)
        => _urlop?.EnsureAssignmentsAllowedAsync(shopId, year, month,
            slots.Where(x => x.EmployeeId is > 0).Select(x => (x.EmployeeId!.Value, x.DayOfMonth)), ct) ?? Task.CompletedTask;

    private async Task<Microsoft.EntityFrameworkCore.Storage.IDbContextTransaction?> BeginAssignmentTransactionAsync(CancellationToken ct)
        => _db is not null && _db.Database.CurrentTransaction is null ? await _db.Database.BeginTransactionAsync(ct) : null;

    private async Task<IReadOnlyList<FixedScheduleCell>> LoadFixedCellsAsync(int graphId, CancellationToken ct)
    {
        if (_db is null) return [];
        var locks = await _db.ScheduleCellLocks.AsNoTracking().Where(cell => cell.ScheduleId == graphId)
            .OrderBy(cell => cell.EmployeeId).ThenBy(cell => cell.DayOfMonth).ToListAsync(ct);
        if (locks.Count == 0) return [];
        var slots = (await LoadGraphSlotsAsync(graphId, ct)).ToLookup(slot => (slot.EmployeeId, slot.DayOfMonth));
        return locks.Select(cell => new FixedScheduleCell(cell.EmployeeId, cell.DayOfMonth,
            slots[((int?)cell.EmployeeId, cell.DayOfMonth)].ToList())).ToList();
    }

    private static IEnumerable<(int Start, int End)> FixedIntervalContent(FixedScheduleCell cell) =>
        cell.Slots.Select(slot =>
        {
            if (!FixedScheduleAssignments.TryReadInterval(slot, out var time))
                throw new ValidationException($"Check the locked intervals for employee {cell.EmployeeId} on day {cell.DayOfMonth}.");
            return (time.Start, time.End);
        }).Order();

    private async Task VerifyFixedCellsAsync(int graphId, IReadOnlyList<FixedScheduleCell> expected, CancellationToken ct)
    {
        var current = await LoadFixedCellsAsync(graphId, ct);
        static IEnumerable<string> Fingerprint(IEnumerable<FixedScheduleCell> cells) => cells.Select(cell =>
            $"{cell.EmployeeId}/{cell.DayOfMonth}:" + string.Join(";", cell.Slots
                .Select(slot => $"{slot.Id},{slot.FromTime},{slot.ToTime},{slot.Status}").Order(StringComparer.Ordinal)));
        if (!Fingerprint(expected).SequenceEqual(Fingerprint(current)))
            throw new ValidationException("Cell locks or assignments changed. Refresh and generate again.");
    }

    private async Task<int> ReplaceGeneratedSlotsAsync(
        ScheduleModel schedule,
        IEnumerable<ScheduleSlotModel> generatedSlots,
        bool overwrite,
        CancellationToken ct)
    {
        await using var transaction = await BeginAssignmentTransactionAsync(ct);
        var graphId = schedule.Id;
        var graph = await _scheduleRepo.GetByIdAsync(graphId, ct) ?? throw new KeyNotFoundException("Schedule not found.");
        await VerifyFixedCellsAsync(graphId, schedule.FixedCells ?? [], ct);
        if (graph.Year != schedule.Year || graph.Month != schedule.Month || graph.ShopId != schedule.ShopId)
            throw new ValidationException("The schedule or request changed. Refresh and try again.");
        var appendFixed = overwrite ? null : schedule.FixedCells?.Select(cell => ((int?)cell.EmployeeId, cell.DayOfMonth)).ToHashSet();
        var slots = generatedSlots.Where(slot => appendFixed?.Contains((slot.EmployeeId, slot.DayOfMonth)) != true).ToList();
        await EnsureNoPendingCorrectionsAsync(graphId, ct);
        await EnsureUrlopAssignmentsAsync(graph.ShopId, graph.Year, graph.Month, slots, ct);
        try
        {
            var beforeAssignments = _db is null ? null : await ScheduleModificationAudit.ReadAsync(_db, [graphId], ct);
            var written = await _slotRepo
                .ReplaceForScheduleAsync(graphId, slots.Select(x => x.ToDal()), overwrite, ct)
                .ConfigureAwait(false);
            if (beforeAssignments is not null)
                await ScheduleModificationAudit.RecordAsync(_db!, [graphId], beforeAssignments, true, "manager", ct);
            if (transaction is not null) await transaction.CommitAsync(ct);
            return written;
        }
        catch (DbUpdateException)
        {
            throw new ValidationException("Duplicate slot constraint violated. Try overwrite=true.");
        }
    }

    private async Task<T> ExecuteUnderGraphGenerationLockAsync<T>(
        int graphId,
        CancellationToken ct,
        Func<CancellationToken, Task<T>> action)
    {
        var semaphore = GenerateLocks.GetOrAdd(graphId, _ => new SemaphoreSlim(1, 1));
        await semaphore.WaitAsync(ct).ConfigureAwait(false);

        try
        {
            return await action(ct).ConfigureAwait(false);
        }
        finally
        {
            semaphore.Release();
        }
    }

    /// <summary>
    /// Manual slot replacement accepts a loosely ordered payload from the editor.
    /// Before persisting we:
    /// 1. normalize schedule ownership and time strings,
    /// 2. group logically identical slots,
    /// 3. validate split shifts per employee/day,
    /// 4. rebuild slot numbers so storage stays dense and deterministic.
    /// </summary>
    private static List<ScheduleSlotModel> NormalizeReplacementSlots(IEnumerable<ScheduleSlotModel> slots, int graphId)
    {
        var normalizedInput = slots
            .Where(slot => slot is not null)
            .Select(slot =>
            {
                var employeeId = slot.EmployeeId is > 0 ? slot.EmployeeId : null;

                return new ScheduleSlotModel
                {
                    Id = employeeId.HasValue ? 0 : slot.Id,
                    ScheduleId = graphId,
                    DayOfMonth = slot.DayOfMonth,
                    SlotNo = Math.Max(1, slot.SlotNo),
                    FromTime = slot.FromTime.Trim(),
                    ToTime = slot.ToTime.Trim(),
                    EmployeeId = employeeId,
                    Status = employeeId.HasValue ? SlotStatus.ASSIGNED : SlotStatus.UNFURNISHED,
                };
            })
            .ToList();

        ValidateAssignedEmployeeIntervals(normalizedInput);

        var normalizedSlots = new List<ScheduleSlotModel>(normalizedInput.Count);

        foreach (var group in normalizedInput
            .GroupBy(slot => new { slot.DayOfMonth, slot.FromTime, slot.ToTime })
            .OrderBy(group => group.Key.DayOfMonth)
            .ThenBy(group => group.Key.FromTime, StringComparer.Ordinal)
            .ThenBy(group => group.Key.ToTime, StringComparer.Ordinal))
        {
            var seenEmployeeIds = new HashSet<int>();
            var nextSlotNo = 1;

            foreach (var slot in group
                .OrderBy(slot => slot.SlotNo)
                .ThenBy(slot => slot.EmployeeId ?? int.MaxValue))
            {
                if (slot.EmployeeId is int employeeId && employeeId > 0 && !seenEmployeeIds.Add(employeeId))
                {
                    continue;
                }

                slot.SlotNo = nextSlotNo++;
                normalizedSlots.Add(slot);
            }
        }

        return normalizedSlots;
    }

    private static void ValidateAssignedEmployeeIntervals(IReadOnlyCollection<ScheduleSlotModel> slots)
    {
        foreach (var employeeDay in slots
            .Where(slot => slot.EmployeeId is > 0)
            .GroupBy(slot => new { EmployeeId = slot.EmployeeId!.Value, slot.DayOfMonth }))
        {
            if (employeeDay.Count() > MaxAssignedIntervalsPerEmployeeDay)
            {
                throw new ValidationException(
                    $"An employee can have no more than {MaxAssignedIntervalsPerEmployeeDay} time ranges in one day.");
            }

            var uniqueIntervals = new HashSet<(int FromMinutes, int ToMinutes)>();
            var intervals = new List<(int FromMinutes, int ToMinutes)>();

            foreach (var slot in employeeDay)
            {
                if (!ScheduleMatrixEngine.TryParseTime(slot.FromTime, out var fromTime) ||
                    !ScheduleMatrixEngine.TryParseTime(slot.ToTime, out var toTime))
                {
                    throw new ValidationException("Schedule slot times must use a valid HH:mm format.");
                }

                var fromMinutes = (int)fromTime.TotalMinutes;
                var toMinutes = (int)toTime.TotalMinutes;
                if (fromMinutes < 0 || fromMinutes >= 24 * 60 || toMinutes < 0 || toMinutes >= 24 * 60)
                {
                    throw new ValidationException("Schedule slot times must be within one 24-hour day.");
                }

                if (toMinutes < fromMinutes)
                {
                    toMinutes += 24 * 60;
                }

                if (toMinutes == fromMinutes)
                {
                    throw new ValidationException("Schedule slot end time must differ from its start time.");
                }

                if (!uniqueIntervals.Add((fromMinutes, toMinutes)))
                {
                    throw new ValidationException(
                        "The same time range cannot be entered more than once for one employee and day.");
                }

                intervals.Add((fromMinutes, toMinutes));
            }

            intervals.Sort((left, right) => left.FromMinutes != right.FromMinutes
                ? left.FromMinutes.CompareTo(right.FromMinutes)
                : left.ToMinutes.CompareTo(right.ToMinutes));

            for (var index = 1; index < intervals.Count; index++)
            {
                if (intervals[index].FromMinutes < intervals[index - 1].ToMinutes)
                {
                    throw new ValidationException("Time ranges for one employee and day cannot overlap.");
                }
            }
        }
    }

    private async Task EnsureGraphEmployeeIsUniqueAsync(int graphId, int employeeId, int? excludeGraphEmployeeId, CancellationToken ct)
    {
        if (employeeId <= 0)
        {
            throw ValidationException.ForField(nameof(ScheduleEmployeeModel.EmployeeId), "Employee is required.");
        }

        if (await _employeeRepo
                .ExistsForScheduleAsync(graphId, employeeId, excludeGraphEmployeeId, ct)
                .ConfigureAwait(false))
        {
            throw ValidationException.ForField(nameof(ScheduleEmployeeModel.EmployeeId), "This employee is already added to the graph.");
        }
    }

    private Task<DataAccessLayer.Models.ContainerModel?> TryGetContainerAsync(int containerId, CancellationToken ct)
        => _repo.GetByIdAsync(containerId, ct);

    private async Task<DataAccessLayer.Models.ScheduleModel?> TryGetOwnedGraphAsync(int containerId, int graphId, CancellationToken ct)
    {
        if (await TryGetContainerAsync(containerId, ct).ConfigureAwait(false) is null)
        {
            return null;
        }

        var existing = await _scheduleRepo.GetByIdAsync(graphId, ct).ConfigureAwait(false);
        if (existing is null || existing.ContainerId != containerId)
        {
            return null;
        }

        return existing;
    }

    private async Task<DataAccessLayer.Models.ScheduleModel> EnsureGraphOwnershipAsync(int containerId, int graphId, CancellationToken ct)
    {
        await EnsureContainerExistsAsync(containerId, ct).ConfigureAwait(false);

        var existing = await _scheduleRepo.GetByIdAsync(graphId, ct).ConfigureAwait(false)
            ?? throw new KeyNotFoundException($"Graph with id {graphId} was not found.");

        if (existing.ContainerId != containerId)
        {
            throw new KeyNotFoundException("Graph not found in container");
        }

        return existing;
    }

    private async Task EnsureSlotBelongsToGraphAsync(int graphId, int slotId, CancellationToken ct)
    {
        var existing = await _slotRepo.GetByIdAsync(slotId, ct).ConfigureAwait(false)
            ?? throw new KeyNotFoundException($"Slot with id {slotId} was not found.");

        if (existing.ScheduleId != graphId)
        {
            throw new KeyNotFoundException("Slot not found in graph.");
        }
    }

    private async Task EnsureGraphEmployeeBelongsToGraphAsync(int graphId, int graphEmployeeId, CancellationToken ct)
    {
        var existing = await _employeeRepo.GetByIdAsync(graphEmployeeId, ct).ConfigureAwait(false)
            ?? throw new KeyNotFoundException($"Graph employee with id {graphEmployeeId} was not found.");

        if (existing.ScheduleId != graphId)
        {
            throw new KeyNotFoundException("Graph employee not found in graph.");
        }
    }

    private async Task EnsureCellStyleBelongsToGraphAsync(int graphId, int styleId, CancellationToken ct)
    {
        var existing = await _cellStyleRepo.GetByIdAsync(styleId, ct).ConfigureAwait(false)
            ?? throw new KeyNotFoundException($"Cell style with id {styleId} was not found.");

        if (existing.ScheduleId != graphId)
        {
            throw new KeyNotFoundException("Cell style not found in graph.");
        }
        await EnsureNoCellLocksAsync(graphId, ct, existing.EmployeeId, existing.DayOfMonth);
        await EnsureNoPendingCorrectionsAsync(graphId, ct, existing.EmployeeId, existing.DayOfMonth);
    }

    private async Task<ScheduleSlotModel> CreateGraphSlotCoreAsync(ScheduleSlotModel model, CancellationToken ct)
    {
        try
        {
            var created = await _slotRepo.AddAsync(model.ToDal(), ct).ConfigureAwait(false);
            return created.ToContract();
        }
        catch (DbUpdateException)
        {
            throw new ValidationException(DuplicateSlotMessage);
        }
    }

    private async Task UpdateGraphSlotCoreAsync(ScheduleSlotModel model, CancellationToken ct)
    {
        try
        {
            await _slotRepo.UpdateAsync(model.ToDal(), ct).ConfigureAwait(false);
        }
        catch (DbUpdateException)
        {
            throw new ValidationException(DuplicateSlotMessage);
        }
    }
}
