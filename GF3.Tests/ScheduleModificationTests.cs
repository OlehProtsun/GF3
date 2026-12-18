using System.Security.Claims;
using BusinessLogicLayer.Contracts.Enums;
using BusinessLogicLayer.Contracts.Models;
using BusinessLogicLayer.Generators;
using BusinessLogicLayer.Services;
using DataAccessLayer.Administration;
using DataAccessLayer.Models.DataBaseContext;
using DataAccessLayer.Repositories;
using GF3.Tests.Infrastructure;
using Microsoft.AspNetCore.DataProtection;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Microsoft.EntityFrameworkCore;
using WebApi.Contracts.Containers.Graphs;
using WebApi.Contracts.Containers.Graphs.Slots;
using WebApi.Controllers;
using WebApi.Services;

namespace GF3.Tests;

public sealed class ScheduleModificationTests
{
    private sealed class FixedGenerator : IScheduleGenerator
    {
        public Task<IList<ScheduleSlotModel>> GenerateAsync(ScheduleModel schedule, IEnumerable<AvailabilityGroupModel> availabilities,
            IEnumerable<ScheduleEmployeeModel> employees, IProgress<int>? progress = null, CancellationToken ct = default)
            => Task.FromResult<IList<ScheduleSlotModel>>([.. new[] {2,3}.Select(day => new ScheduleSlotModel {
                ScheduleId=schedule.Id, EmployeeId=employees.First().EmployeeId, DayOfMonth=day,
                SlotNo=1, FromTime="08:00", ToTime="12:00", Status=SlotStatus.ASSIGNED })]);
    }

    private static ContainersController Controller(AppDbContext db, int manager = 4)
    {
        var service = new ContainerService(new ContainerRepository(db), new ScheduleRepository(db), new SchedulePresetRepository(db),
            new ScheduleSlotRepository(db), new ScheduleEmployeeRepository(db), new ScheduleCellStyleRepository(db),
            new AvailabilityGroupRepository(db), new FixedGenerator(), db: db);
        return new ContainersController(service, new NoopWorkflowLogService(), new NoopRealtimeNotifier(),
            db: db, receiptProtection: new EphemeralDataProtectionProvider())
        {
            ControllerContext = new() { HttpContext = new DefaultHttpContext { User = new ClaimsPrincipal(
                new ClaimsIdentity([new Claim("manager_id", manager.ToString()), new Claim(ClaimTypes.Role, "manager")], "test")) } }
        };
    }

    private static GenerateGraphPreviewRequest Request(int? graph, int shop, int employee) => new() {
        GraphId=graph, Graph=new() { ShopId=shop, Name="Preview", Year=2026, Month=2, PeoplePerShift=1,
            Shift1Time="08:00 - 16:00", Shift2Time="16:00 - 20:00", MaxHoursPerEmpMonth=400,
            MaxConsecutiveDays=31, MaxConsecutiveFull=31, MaxFullPerMonth=31 },
        Employees=[new() { EmployeeId=employee }] };
    private static CreateGraphSlotRequest Slot(int day, int employee, string end="12:00") => new() {
        DayOfMonth=day, EmployeeId=employee, FromTime="08:00", ToTime=end, SlotNo=1, Status=SlotStatus.ASSIGNED };

    [Fact]
    public async Task ActualPreviewAndMixedMatrixSaveCountOnlyVerifiedChangesAndSkipRetries()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        var (container, graph, employee) = await ContainerServiceTests.SeedGenerationAsync(database);
        await using var db = database.CreateContext();
        var api = Controller(db);
        var req = Request(graph, (await db.Schedules.FindAsync(graph))!.ShopId, employee);
        var preview = Assert.IsType<GenerateGraphResponse>(Assert.IsType<OkObjectResult>((await api.GenerateGraphPreview(container, req, default)).Result).Value);
        Assert.NotEmpty(preview.GenerationReceipt!);
        Assert.False(await db.ScheduleModificationEvents.AnyAsync());
        var save = new ReplaceGraphSlotsRequest { GenerationReceipt=preview.GenerationReceipt,
            Slots=[Slot(2, employee), Slot(3, employee, "13:00"), Slot(4, employee)] };
        Assert.IsType<NoContentResult>(await api.ReplaceGraphSlots(container, graph, save, default));
        var row = await db.ScheduleModificationEvents.SingleAsync();
        Assert.Equal((1,2), (row.AutomaticCount,row.ManualCount));
        Assert.IsType<NoContentResult>(await api.ReplaceGraphSlots(container, graph, save, default));
        Assert.Single(await db.ScheduleModificationEvents.ToListAsync());

        save.ExpectedAssignments="stale";
        save.Slots=[];
        Assert.IsType<ConflictObjectResult>(await api.ReplaceGraphSlots(container, graph, save, default));
        Assert.Single(await db.ScheduleModificationEvents.ToListAsync());
        save.ExpectedAssignments=null;
        Assert.IsType<NoContentResult>(await api.ReplaceGraphSlots(container, graph, save, default));
        Assert.Equal(3, await db.ScheduleModificationEvents.Where(e=>e.OperationId!=row.OperationId).Select(e=>e.ManualCount).SingleAsync());
    }

    private sealed class DraftClock(DateTimeOffset now) : TimeProvider
    {
        public override DateTimeOffset GetUtcNow() => now;
        public void Advance(TimeSpan span) => now = now.Add(span);
    }

    [Fact]
    public async Task NewDraftSurvivesOvernightButOnlyOneCreatedGraphCanConsumeItEvenAfterLogPurge()
    {
        await using var database=await SqliteTestDatabase.CreateAsync();
        var (container, graph, employee)=await ContainerServiceTests.SeedGenerationAsync(database);
        var clock=new DraftClock(DateTimeOffset.UtcNow);
        await using var db=database.CreateContext(clock);
        var api=Controller(db);
        var req=Request(null,(await db.Schedules.FindAsync(graph))!.ShopId,employee);
        var preview=Assert.IsType<GenerateGraphResponse>(Assert.IsType<OkObjectResult>((await api.GenerateGraphPreview(container,req,default)).Result).Value);
        req.Graph.GenerationReceipt=preview.GenerationReceipt;
        async Task<GraphDto> Create(string name)
        {
            req.Graph.Name=name;
            var created=Assert.IsType<GraphDto>(Assert.IsType<CreatedAtActionResult>((await api.CreateGraph(container,req.Graph,default)).Result).Value);
            db.ScheduleEmployees.Add(new() { ScheduleId=created.Id, EmployeeId=employee });
            await db.SaveChangesAsync();
            return created;
        }
        var a=await Create("Draft A"); var b=await Create("Draft B");
        Assert.NotEmpty(a.GenerationReceipt!); Assert.NotEmpty(b.GenerationReceipt!);
        clock.Advance(TimeSpan.FromDays(2));
        async Task Save(GraphDto g) => Assert.IsType<NoContentResult>(await api.ReplaceGraphSlots(container,g.Id,
            new() { GenerationReceipt=g.GenerationReceipt, Slots=[Slot(2,employee),Slot(3,employee)] },default));
        await Save(a);
        Assert.Equal(2,(await db.ScheduleModificationEvents.AsNoTracking().SingleAsync()).AutomaticCount);
        await Save(b);
        Assert.Equal(2,await db.ScheduleModificationEvents.SumAsync(e=>e.ManualCount));
        Assert.Null((await Create("Already consumed")).GenerationReceipt);
        await new WorkflowLogService(db,new NoopRealtimeNotifier(),timeProvider: clock).DeleteAllAsync();
        Assert.Null((await Create("After purge")).GenerationReceipt);
    }

    [Fact]
    public async Task PersistedGenerationCountsAssignedCellsNotCommandsOrDryRuns()
    {
        await using var database=await SqliteTestDatabase.CreateAsync();
        var (container,graph,_) = await ContainerServiceTests.SeedGenerationAsync(database);
        await using var db=database.CreateContext();
        var api=Controller(db);
        await api.GenerateGraph(container,graph,new() { DryRun=true },default);
        Assert.False(await db.ScheduleModificationEvents.AnyAsync());
        await api.GenerateGraph(container,graph,new(),default);
        await api.GenerateGraph(container,graph,new(),default);
        var row=await db.ScheduleModificationEvents.SingleAsync();
        Assert.Equal((2,0),(row.AutomaticCount,row.ManualCount));
    }

    [Fact]
    public async Task RollbackAndRecordingPolicyApplyToAssignmentsAndAggregatesTogether()
    {
        await using var database=await SqliteTestDatabase.CreateAsync();
        var (_,graph,employee)=await ContainerServiceTests.SeedGenerationAsync(database);
        await using var db=database.CreateContext();
        async Task Write(bool commit,string role,string operation)
        {
            await using var tx=await db.Database.BeginTransactionAsync();
            var before=await ScheduleModificationAudit.ReadAsync(db,[graph],default);
            var day=await db.ScheduleSlots.CountAsync()+1;
            db.ScheduleSlots.Add(TestDataFactory.CreateDalSlot(graph,day,1,employee,"10:00","12:00"));
            await db.SaveChangesAsync();
            await ScheduleModificationAudit.RecordAsync(db,[graph],before,true,role,default,operation);
            if(commit) await tx.CommitAsync();
        }
        await Write(false,"manager","rollback");
        db.ChangeTracker.Clear();
        Assert.False(await db.ScheduleSlots.AnyAsync()); Assert.False(await db.ScheduleModificationEvents.AnyAsync());
        var logs=new WorkflowLogService(db,new NoopRealtimeNotifier());
        await logs.UpdateSettingsAsync(true,"employees");
        await Write(true,"manager","excluded");
        Assert.False(await db.ScheduleModificationEvents.AnyAsync());
        await Write(true,"employee","included");
        Assert.Single(await db.ScheduleModificationEvents.ToListAsync());
        await logs.UpdateSettingsAsync(false,"all");
        await Write(true,"employee","disabled");
        Assert.Single(await db.ScheduleModificationEvents.ToListAsync());
        Assert.Null((await db.ScheduleModificationCoverage.AsNoTracking().SingleAsync()).WorkflowCompleteFromUnix);
        await logs.UpdateSettingsAsync(true,"all");
        Assert.NotNull((await db.ScheduleModificationCoverage.AsNoTracking().SingleAsync()).WorkflowCompleteFromUnix);
        await logs.DeleteAllAsync();
        Assert.False(await db.ScheduleModificationEvents.AnyAsync());
        Assert.Equal(3,await db.ScheduleSlots.CountAsync());
    }

    [Theory]
    [InlineData(false, 2)]
    [InlineData(true, 4)]
    public async Task AcceptedSwapOrExchangeIsOneAutomaticOperation(bool exchange, int expected)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var scenario = new ShiftSwapScenario(Kind: exchange ? SwapKind.Exchange : SwapKind.Give, Scope: SwapScope.Private);
        var fixture = await ShiftSwapScenarioFactory.SeedAsync(db, scenario);
        var owner = ShiftSwapScenarioFactory.EmployeeController(db, fixture.Owner);
        var recipient = ShiftSwapScenarioFactory.EmployeeController(db, fixture.Target);
        var created = Assert.IsType<WebApi.Contracts.ShiftSwaps.ShiftSwapDto>(Assert.IsType<CreatedAtActionResult>(
            (await owner.Create(ShiftSwapScenarioFactory.Request(fixture, scenario), default)).Result).Value);
        Assert.False(await db.ScheduleModificationEvents.AnyAsync());
        Assert.IsType<OkObjectResult>((await recipient.Accept(created.Id, default)).Result);
        var row = await db.ScheduleModificationEvents.SingleAsync();
        Assert.Equal((expected, 0), (row.AutomaticCount, row.ManualCount));
    }

    [Fact]
    public async Task CorrectionApprovalIsAutomaticAndActualRestoreIsManualButNoOpCheckoutIsNotRecorded()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext();
        var f = await ShiftCorrectionControllerTests.SeedAsync(db);
        var manager = ShiftCorrectionControllerTests.ManagerController(db, f);
        var versions = new GraphVersionsController(db,new NoopWorkflowLogService(), new NoopRealtimeNotifier(),new ScheduleVersionCommitService(db))
            { ControllerContext = manager.ControllerContext };
        await versions.GetTree(f.ContainerId, f.ScheduleId, default);
        var initial = await db.ScheduleVersions.AsNoTracking().SingleAsync();
        var created = Assert.IsType<WebApi.Contracts.ShiftCorrections.ShiftCorrectionRequestDto>(Assert.IsType<CreatedAtActionResult>(
            (await ShiftCorrectionControllerTests.EmployeeController(db, f).Create(new() { ScheduleId=f.ScheduleId, ScheduleSlotId=f.MorningSlotId,
                RequestedFromTime="08:00", RequestedToTime="12:30" }, default)).Result).Value);
        Assert.False(await db.ScheduleModificationEvents.AnyAsync());
        Assert.IsType<OkObjectResult>((await manager.Approve(f.ContainerId,f.ScheduleId,created.Id,new() { HighlightColor="#DBEAFE" },default)).Result);
        Assert.Equal((1,0), await db.ScheduleModificationEvents.AsNoTracking().Select(e=>new ValueTuple<int,int>(e.AutomaticCount,e.ManualCount)).SingleAsync());
        db.ChangeTracker.Clear();
        Assert.IsType<OkObjectResult>((await versions.Checkout(f.ContainerId,f.ScheduleId,initial.Id,default)).Result);
        Assert.IsType<OkObjectResult>((await versions.Checkout(f.ContainerId,f.ScheduleId,initial.Id,default)).Result);
        var rows=await db.ScheduleModificationEvents.AsNoTracking().ToListAsync();
        Assert.Equal(2,rows.Count);
        Assert.Equal(1,rows.Sum(r=>r.ManualCount));
        Assert.Equal(1,rows.Sum(r=>r.AutomaticCount));
    }

    [Fact]
    public void ReceiptsSurviveOvernightRequireMatchingActorAndGraphAndNeverAttestInputLocks()
    {
        var provider=new EphemeralDataProtectionProvider();
        ScheduleModificationAudit.Cell cell=new(0,8,2), locked=new(0,8,3);
        var token=ScheduleGenerationReceipt.Issue(provider,11,12,0,9,2026,3,100, new(),new() {
            [cell]="08:00-14:00",[locked]="08:00-13:00"}, [(8,3)]);
        var rebound=ScheduleGenerationReceipt.Rebind(provider,token,11,12,123,9,2026,3,104);
        Assert.NotNull(rebound);
        Assert.Null(ScheduleGenerationReceipt.Rebind(provider,token,11,12,123,9,2025,3,104));
        Assert.Null(ScheduleGenerationReceipt.Read(provider,token,11,12,123,105));
        Assert.Null(ScheduleGenerationReceipt.Read(provider,rebound,10,12,123,105));
        Assert.Null(ScheduleGenerationReceipt.Read(provider,rebound,11,13,123,105));
        Assert.Null(ScheduleGenerationReceipt.Read(provider,rebound,11,12,124,105));
        Assert.NotNull(ScheduleGenerationReceipt.Read(provider,rebound,11,12,123,100+72*3600));
        Assert.Null(ScheduleGenerationReceipt.Read(provider,"not a protected proof",11,12,123,105));
        var verified=ScheduleGenerationReceipt.Read(provider,rebound,11,12,123,105)!;
        Assert.Equal(2,Assert.Single(verified.Changes).Day);
    }
}
