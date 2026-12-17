using System.Net.Http.Json;
using DataAccessLayer.Models;
using DataAccessLayer.Models.Enums;
using GF3.Tests.Infrastructure;
using Microsoft.EntityFrameworkCore;
using WebApi.Contracts.EmployeeAvailability;
using WebApi.Services;
using static GF3.Tests.EmployeePushNotificationSourceTests;

namespace GF3.Tests;

public sealed class EmployeeAvailabilityReminderTests
{
    private static bool IsReminder(EmployeePushCandidate candidate) =>
        candidate.NotificationId.StartsWith("availability-reminder:", StringComparison.Ordinal);

    [Theory]
    [InlineData("en", "Availability reminder · 24h", "until")]
    [InlineData("uk", "Нагадування про доступність · 24 год", "до")]
    [InlineData("pl", "Przypomnienie o dostępności · 24 godz.", "do")]
    public async Task InboxAndPushShareDeadlinesAndSelfServiceSaveCancelsAllStages(string language, string title, string until)
    {
        await using var host = await ManagerWorkspaceTestHost.CreateAsync();
        var now = DateTimeOffset.UtcNow;
        var end = now.AddHours(36);
        await using var db = host.Database.CreateContext();
        var account = await db.EmployeeAccounts.SingleAsync();
        account.Language = language;
        var group = await db.AvailabilityGroups.SingleAsync();
        group.PublicationStatus = AvailabilityPublicationStatus.Public;
        group.VisibleFromUtc = now.AddHours(-1);
        group.VisibleToUtc = end;
        group.Members.Add(new() { EmployeeId = 1, Days = Enumerable.Range(1, 30)
            .Select(day => new AvailabilityGroupDayModel { DayOfMonth = day, Kind = AvailabilityKind.NONE }).ToList() });
        await db.SaveChangesAsync();
        await host.Login("employee");
        var dto = Assert.Single((await host.Client.GetFromJsonAsync<EmployeeAvailabilityGroupDto[]>("/api/employee-availability"))!);
        Assert.Equal([24, 6, 1], dto.Reminders.Select(x => x.Hours));
        Assert.Null(dto.EmployeeLastModifiedAtUtc);
        Assert.Equal(30, dto.Slots.Count);
        var source = Source(db);
        async Task<EmployeePushCandidate[]> At(DateTimeOffset instant)
            => (await source.GetCurrentAsync(1, instant, default)).Where(IsReminder).ToArray();
        Assert.Empty(await At(end.AddHours(-24).AddTicks(-1)));
        foreach (var stage in dto.Reminders)
        {
            var active = Assert.Single(await At(end.AddHours(-stage.Hours)));
            Assert.Equal(stage.NotificationId, active.NotificationId);
            Assert.Equal(stage.OccurredAtUtc, active.OccurredAtUtc);
            Assert.Equal(stage.ExpiresAtUtc, active.ExpiresAtUtc);
            Assert.Equal(stage.NotificationId, Assert.Single(await At(stage.ExpiresAtUtc.AddTicks(-1))).NotificationId);
            Assert.Equal("availability", active.Tone);
            Assert.Equal("/availability", active.Url);
            Assert.Contains(stage.Hours.ToString(), active.Title);
            Assert.Contains(until + " " + TimeZoneInfo.ConvertTime(end, TimeZoneInfo.FindSystemTimeZoneById("Europe/Warsaw"))
                .ToString("dd.MM HH:mm", System.Globalization.CultureInfo.InvariantCulture), active.Body);
            if (stage.Hours == 24) Assert.Equal(title, active.Title);
        }
        Assert.Equal(3, dto.Reminders.Select(x => x.NotificationId).Distinct().Count());
        Assert.Empty(await At(end));
        // Even a deliberate "unavailable all month" save is a real answer.
        using var saved = await host.Client.PutAsJsonAsync("/api/employee-availability/1/slots",
            new { slots = dto.Slots.Select(day => new { day.DayOfMonth, day.Kind }) });
        saved.EnsureSuccessStatusCode();
        var submitted = (await saved.Content.ReadFromJsonAsync<EmployeeAvailabilityGroupDto>())!;
        Assert.NotNull(submitted.EmployeeLastModifiedAtUtc);
        Assert.Empty(submitted.Reminders);
        Assert.Empty(await At(end.AddHours(-6)));
    }

    [Fact]
    public async Task ScopeIsPerMemberAndGroup_OneFilledCellAndAutomaticContractsAreExcluded()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext(new FixedClock());
        var (owner, recipient, _, _) = await Seed(db);
        var automatic = TestDataFactory.CreateDalEmployee("Automatic", "Worker");
        automatic.ContractType = EmploymentContractTypes.OPrace;
        db.Add(automatic);
        await db.SaveChangesAsync();
        var group = new AvailabilityGroupModel
        {
            Name = "Open", Month = 11, Year = 2026, VisibleFromUtc = Now, VisibleToUtc = Now.AddDays(2),
            PublicationStatus = AvailabilityPublicationStatus.Public,
            Members = [new() { EmployeeId = owner }, new() { EmployeeId = automatic.Id },
                new() { EmployeeId = recipient, Days = [new() { DayOfMonth = 2, Kind = AvailabilityKind.ANY }] }],
        };
        var other = new AvailabilityGroupModel
        {
            Name = "Other", Month = 11, Year = 2026, VisibleFromUtc = Now, VisibleToUtc = Now.AddDays(2),
            PublicationStatus = AvailabilityPublicationStatus.Public, Members = [new() { EmployeeId = recipient }],
        };
        db.AddRange(group, other);
        await db.SaveChangesAsync();
        async Task<EmployeePushCandidate[]> Due(int employeeId)
            => (await Source(db).GetCurrentAsync(employeeId, Now.AddDays(1), default)).Where(IsReminder).ToArray();
        Assert.Empty(await Due(automatic.Id));
        Assert.Contains(AvailabilityNotificationTiming.Id(group), Assert.Single(await Due(owner)).NotificationId);
        Assert.Contains(AvailabilityNotificationTiming.Id(other), Assert.Single(await Due(recipient)).NotificationId);
        var filled = group.Members.Single(x => x.EmployeeId == recipient).Days.Single();
        filled.Kind = AvailabilityKind.INT;
        filled.IntervalStr = "09:00 - 15:00";
        other.PublicationStatus = AvailabilityPublicationStatus.Private;
        await db.SaveChangesAsync();
        Assert.Empty(await Due(recipient));
        filled.Kind = AvailabilityKind.NONE;
        filled.IntervalStr = "holiday";
        await db.SaveChangesAsync();
        Assert.Empty(await Due(recipient));
        group.Members.Remove(group.Members.Single(m => m.EmployeeId == owner));
        await db.SaveChangesAsync();
        Assert.Empty(await Due(owner));
    }

    [Fact]
    public void StartsAfterEligibility_DeadlineAndPublicationControlIdentity()
    {
        var deadline = Now.AddHours(24);
        var stages = AvailabilityReminderSchedule.Build("A", Now, Now, deadline, null, false);
        Assert.Equal([6, 1], stages.Select(x => x.Hours));
        Assert.Empty(AvailabilityReminderSchedule.Build("A", deadline.AddMinutes(-30), Now, deadline, null, false));
        Assert.Empty(AvailabilityReminderSchedule.Build("A", Now, deadline.AddMinutes(-30), deadline, null, false));
        Assert.Empty(AvailabilityReminderSchedule.Build("A", Now, Now, null, null, false));
        var extended = AvailabilityReminderSchedule.Build("A", Now, Now, deadline.AddHours(8), null, false);
        var republished = AvailabilityReminderSchedule.Build("B", Now, Now, deadline, null, false);
        Assert.NotEqual(stages[0].NotificationId, extended.Single(x => x.Hours == 6).NotificationId);
        Assert.NotEqual(stages[0].NotificationId, republished[0].NotificationId);
        Assert.Equal(deadline.AddHours(8), extended[^1].ExpiresAtUtc);
    }
}
