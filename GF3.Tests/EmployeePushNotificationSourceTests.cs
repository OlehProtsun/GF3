using System.Text.Json;
using DataAccessLayer.Models;
using DataAccessLayer.Models.DataBaseContext;
using DataAccessLayer.Models.Enums;
using GF3.Tests.Infrastructure;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Options;
using Microsoft.EntityFrameworkCore.Infrastructure;
using Microsoft.EntityFrameworkCore.Migrations;
using WebApi.Services;

namespace GF3.Tests;

public sealed class EmployeePushNotificationSourceTests
{
    [Theory]
    [InlineData("pl")]
    [InlineData("uk")]
    [InlineData("en")]
    [InlineData("unknown")]
    public void Messages_AreConciseForEveryEvent_AndPreserveUnicodeAndTimeContext(string language)
    {
        var formatter = new EmployeePushMessages(language);
        var name = string.Concat(Enumerable.Repeat("Łї😀", 30));
        var prefix = string.Concat(name.EnumerateRunes().Take(24).Select(rune => rune.ToString()));
        foreach (var kind in Enum.GetValues<EmployeePushMessageKind>())
        foreach (var closed in new[] { false, true })
        foreach (var day in new int?[] { 21, null })
        {
            var message = formatter.Format(kind, name, 2026, 10,
                DateTimeOffset.Parse("2026-10-24T21:30:00Z"), closed, day, day is null ? null : "08:00", day is null ? null : "16:00");
            Assert.InRange(message.Title.EnumerateRunes().Count(), 1, 45);
            Assert.InRange(message.Body.EnumerateRunes().Count(), 1, 90);
            Assert.Contains(prefix, message.Body);
            Assert.DoesNotContain(prefix + "Ł", message.Body);
            Assert.DoesNotContain("�", message.Body);
            Assert.DoesNotContain("GF", message.Body);
            if (kind == EmployeePushMessageKind.Availability && !closed) Assert.Contains("24.10 23:30", message.Body);
            if (kind is EmployeePushMessageKind.Swap or EmployeePushMessageKind.OpenShift or EmployeePushMessageKind.AcceptedSwap && day is not null)
            {
                Assert.Contains("21.10.2026", message.Body);
                Assert.Contains("08:00–16:00", message.Body);
            }
        }
        Assert.NotEqual(formatter.Format(EmployeePushMessageKind.Availability, "Name", 2026, 10).Title,
            formatter.Format(EmployeePushMessageKind.Availability, "Name", 2026, 10, closed: true).Title);
        Assert.DoesNotContain("until", formatter.Format(EmployeePushMessageKind.Availability, "Name", 2026, 10).Body);
    }

    [Fact]
    public async Task ArchivedPrivateRejectionNotifiesOnlySenderWithinRetention()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext(new FixedClock());
        var (owner, recipient, schedule, slot) = await Seed(db);
        var offer = Offer(owner, schedule, slot);
        offer.Visibility = ShiftSwapVisibility.Private;
        offer.TargetEmployeeId = recipient;
        offer.Status = ShiftSwapStatus.Rejected;
        offer.RejectedAtUtc = Now.UtcDateTime;
        offer.RejectedByEmployeeId = recipient;
        db.Add(offer);
        await db.SaveChangesAsync();
        await WebApi.ShiftSwaps.ShiftSwapArchive.PreserveCompletedAsync(db, schedule.Id, default, offer.Id);
        Assert.Null(offer.ScheduleSlotId);
        var id = $"swap-rejected:{offer.Id}";
        var source = Source(db);
        var message = Assert.Single(await source.GetCurrentAsync(owner, Now, default), x => x.NotificationId == id);
        Assert.Equal(Now, message.OccurredAtUtc);
        Assert.Equal($"/swap?swapId={offer.Id}", message.Url);
        Assert.Contains($"{slot.FromTime}–{slot.ToTime}", message.Body);
        Assert.DoesNotContain(await source.GetCurrentAsync(recipient, Now, default), x => x.Tone == "swap");
        Assert.DoesNotContain(await source.GetCurrentAsync(owner, Now.AddDays(5), default), x => x.NotificationId == id);
    }

    [Fact]
    public async Task PublicRequiresSharedMembership_PrivateRequiresTarget_AndArchivedAcceptanceStaysOwned()
    {
        await using var database = await SqliteTestDatabase.CreateAsync(); await using var db = database.CreateContext(new FixedClock());
        var (owner, recipient, schedule, slot) = await Seed(db);
        var outsider = TestDataFactory.CreateDalEmployee("Outside", "Container"); db.Add(outsider); await db.SaveChangesAsync();
        var offer = Offer(owner, schedule, slot); db.Add(offer); await db.SaveChangesAsync();
        Assert.DoesNotContain(await Source(db).GetCurrentAsync(outsider.Id, Now, default), x => x.Tone == "swap");
        offer.Visibility = ShiftSwapVisibility.Private; offer.TargetEmployeeId = outsider.Id; await db.SaveChangesAsync();
        Assert.Contains(await Source(db).GetCurrentAsync(outsider.Id, Now, default), x => x.NotificationId == $"swap-public:{offer.Id}");
        Assert.DoesNotContain(await Source(db).GetCurrentAsync(recipient, Now, default), x => x.Tone == "swap");
        offer.ScheduleSlotId = null; await db.SaveChangesAsync();
        Assert.DoesNotContain(await Source(db).GetCurrentAsync(outsider.Id, Now, default), x => x.Tone == "swap");
        offer.Status = ShiftSwapStatus.Accepted; offer.AcceptedAtUtc = Now; offer.ArchivedViewsJson = "{}";
        schedule.PublicationStatus = SchedulePublicationStatus.Private; await db.SaveChangesAsync();
        Assert.Contains(await Source(db).GetCurrentAsync(owner, Now, default), x => x.NotificationId == $"swap-accepted:{offer.Id}");
        Assert.DoesNotContain(await Source(db).GetCurrentAsync(outsider.Id, Now, default), x => x.Tone == "swap");
    }

    [Theory]
    [InlineData("pl", "Twoja oferta jest po terminie")]
    [InlineData("uk", "Ваша пропозиція прострочена")]
    [InlineData("en", "Your offer is overdue")]
    public async Task OverdueWarnings_AreLocalizedOwnerOnlyAndExpireOnClosureOrDeadline(string language, string title)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext(new FixedClock());
        var (owner, recipient, schedule, slot) = await Seed(db);
        schedule.Year = 2026;
        schedule.Month = 10;
        slot.DayOfMonth = 17;
        var privateSlot = TestDataFactory.CreateDalSlot(schedule.Id, 17, 2, owner, "12:00", "16:00");
        var manualSlot = TestDataFactory.CreateDalSlot(schedule.Id, 17, 3, null, "08:00", "16:00");
        db.AddRange(privateSlot, manualSlot,
            new EmployeeAccountModel { EmployeeId = owner, Username = "overdue-owner", PasswordHash = "hash", Language = language });
        await db.SaveChangesAsync();

        var occurred = Now.AddHours(-2);
        var deadline = Now.AddDays(6);
        var publicOffer = Overdue(slot);
        var privateOffer = Overdue(privateSlot);
        privateOffer.Visibility = ShiftSwapVisibility.Private;
        privateOffer.TargetEmployeeId = recipient;
        var manual = Overdue(manualSlot);
        manual.IsManagerCreated = true;
        db.AddRange(publicOffer, privateOffer, manual);
        await db.SaveChangesAsync();

        var candidates = await Warnings(db, owner, Now);
        Assert.Equal(new[] { $"swap-overdue:{publicOffer.Id}" }, candidates.Select(x => x.NotificationId));
        Assert.All(candidates, candidate =>
        {
            Assert.Equal(occurred, candidate.OccurredAtUtc);
            Assert.Equal(deadline, candidate.ExpiresAtUtc);
            Assert.Equal(title, candidate.Title);
            Assert.Contains("17.10.2026", candidate.Body);
            Assert.Contains("25.10.2026, 13:00", candidate.Body); // Warsaw DST ends on this day.
            Assert.Equal($"/swap?swapId={candidate.NotificationId.Split(':')[1]}", candidate.Url);
            Assert.Equal("swap", candidate.Tone);
        });
        Assert.Empty(await Warnings(db, recipient, Now));
        Assert.Empty(await Warnings(db, owner, occurred.AddTicks(-1)));
        Assert.Empty(await Warnings(db, owner, occurred.AddDays(5)));
        Assert.Empty(await Warnings(db, owner, deadline));
        await using var restarted = database.CreateContext(new FixedClock());
        Assert.Equal(candidates, await Warnings(restarted, owner, Now.AddMinutes(1)));

        slot.DayOfMonth = 10;
        publicOffer.AutoCancelAtUtc = Now.AddMinutes(2).UtcDateTime;
        await db.SaveChangesAsync();
        Assert.Empty(await Warnings(db, owner, Now.AddMinutes(2)));

        publicOffer.Status = ShiftSwapStatus.Cancelled;
        privateOffer.Status = ShiftSwapStatus.Accepted;
        await db.SaveChangesAsync();
        Assert.Empty(await Warnings(db, owner, Now.AddMinutes(2)));

        ShiftSwapRequestModel Overdue(ScheduleSlotModel source)
        {
            var offer = Offer(owner, schedule, source);
            offer.CreatedAtUtc = Now.AddDays(-3);
            offer.OverdueNotifiedAtUtc = occurred.UtcDateTime;
            offer.AutoCancelAtUtc = deadline.UtcDateTime;
            return offer;
        }
    }

    [Fact]
    public async Task ClosedWarnings_OccupyRetainedInboxCapacityWithoutBeingDelivered()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext(new FixedClock());
        var (owner, _, schedule, slot) = await Seed(db);
        var offers = Enumerable.Range(0, 80).Select(_ =>
        {
            var offer = Offer(owner, schedule, slot);
            offer.Status = ShiftSwapStatus.Cancelled;
            offer.OverdueNotifiedAtUtc = Now.UtcDateTime;
            offer.AutoCancelAtUtc = Now.AddDays(1).UtcDateTime;
            return offer;
        });
        db.AddRange(offers);
        await db.SaveChangesAsync();

        // The schedule publication is still retained but falls below the 80 newer closed warnings.
        Assert.Empty(await Source(db).GetCurrentAsync(owner, Now, default));
    }

    private static async Task<EmployeePushCandidate[]> Warnings(AppDbContext db, int recipient, DateTimeOffset now)
        => (await Source(db).GetCurrentAsync(recipient, now, default))
            .Where(item => item.NotificationId.StartsWith("swap-overdue:", StringComparison.Ordinal))
            .OrderBy(item => item.NotificationId, StringComparer.Ordinal).ToArray();

    [Fact]
    public async Task RefreshedManagerOfferCreatesOneFreshPushEventForItsVisibleRecipients()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext(new FixedClock());
        var (owner, recipient, schedule, _) = await Seed(db);
        schedule.Year = 2027;
        schedule.Month = 1;
        schedule.AllowSwap = true;
        var slot = TestDataFactory.CreateDalSlot(schedule.Id, 21, 1, null, "09:00", "17:00");
        db.Add(slot);
        await db.SaveChangesAsync();
        var offer = Offer(owner, schedule, slot);
        offer.FromEmployeeId = null;
        offer.IsManagerCreated = true;
        offer.ManualColumnId = 1;
        offer.CreatedAtUtc = Now.AddMinutes(-2);
        offer.RefreshedAtUtc = Now.AddSeconds(-1);
        db.Add(offer);
        await db.SaveChangesAsync();

        var first = Assert.Single(await Source(db).GetCurrentAsync(recipient, Now, default), x => x.NotificationId.StartsWith($"open-shift:{offer.Id}:", StringComparison.Ordinal));
        var retry = Assert.Single(await Source(db).GetCurrentAsync(recipient, Now, default), x => x.NotificationId.StartsWith($"open-shift:{offer.Id}:", StringComparison.Ordinal));
        Assert.Equal(first.NotificationId, retry.NotificationId);
        Assert.Equal(offer.RefreshedAtUtc, first.OccurredAtUtc);

        offer.Visibility = ShiftSwapVisibility.Private;
        offer.TargetEmployeeId = owner;
        await db.SaveChangesAsync();
        Assert.DoesNotContain(await Source(db).GetCurrentAsync(recipient, Now, default), x => x.NotificationId.StartsWith($"open-shift:{offer.Id}:", StringComparison.Ordinal));
        Assert.Contains(await Source(db).GetCurrentAsync(owner, Now, default), x => x.NotificationId == first.NotificationId);
    }

    internal sealed class FixedClock : TimeProvider
    {
        public DateTimeOffset Value = Now;
        public override DateTimeOffset GetUtcNow() => Value;
    }

    internal static readonly DateTimeOffset Now = DateTimeOffset.Parse("2026-10-19T12:00:00+00:00");
    internal static EmployeePushNotificationSource Source(AppDbContext db) => new(db, Options.Create(new Microsoft.AspNetCore.Mvc.JsonOptions()));

    internal static async Task<(int Owner, int Recipient, ScheduleModel Schedule, ScheduleSlotModel Slot)> Seed(AppDbContext db)
    {
        var owner = TestDataFactory.CreateDalEmployee("Owner", "Push");
        var recipient = TestDataFactory.CreateDalEmployee("Recipient", "Push");
        var container = TestDataFactory.CreateDalContainer();
        var shop = TestDataFactory.CreateDalShop();
        db.AddRange(owner, recipient, container, shop);
        await db.SaveChangesAsync();
        var schedule = TestDataFactory.CreateDalSchedule(container.Id, shop.Id);
        schedule.PublicationStatus = SchedulePublicationStatus.Public;
        schedule.PublishedAtUtc = Now.AddHours(-1);
        schedule.Employees.Add(new() { EmployeeId = owner.Id });
        schedule.Employees.Add(new() { EmployeeId = recipient.Id });
        db.Add(schedule);
        await db.SaveChangesAsync();
        await db.Schedules.Where(x => x.Id == schedule.Id).ExecuteUpdateAsync(x => x.SetProperty(s => s.PublishedAtUtc, Now.AddHours(-1)));
        await db.Entry(schedule).ReloadAsync();
        var slot = TestDataFactory.CreateDalSlot(schedule.Id, 1, 1, owner.Id, "08:00", "16:00");
        db.Add(slot);
        await db.SaveChangesAsync();
        return (owner.Id, recipient.Id, schedule, slot);
    }

    internal static ShiftSwapRequestModel Offer(int owner, ScheduleModel schedule, ScheduleSlotModel slot) => new()
    { ScheduleId = schedule.Id, ScheduleSlotId = slot.Id, FromEmployeeId = owner, CreatedAtUtc = Now.AddMinutes(-1), Visibility = ShiftSwapVisibility.Public };

    [Theory]
    [InlineData("pl")]
    [InlineData("uk")]
    [InlineData("en")]
    [InlineData("xx")]
    public async Task FourInboxClasses_HaveCanonicalIdsAndSecureRecipients(string language)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext(new FixedClock());
        var (owner, recipient, schedule, slot) = await Seed(db);
        var futureScheduleMonth = Now.AddMonths(1);
        schedule.Year = futureScheduleMonth.Year;
        schedule.Month = futureScheduleMonth.Month;
        await db.SaveChangesAsync();
        db.Add(new EmployeeAccountModel { EmployeeId = recipient, Username = "recipient", PasswordHash = "hash", Language = language });
        var ordinary = Offer(owner, schedule, slot);
        var manualSlot = TestDataFactory.CreateDalSlot(schedule.Id, 21, 1, null, "08:00", "16:00"); db.Add(manualSlot); await db.SaveChangesAsync();
        var manual = Offer(owner, schedule, manualSlot); manual.FromEmployeeId = null; manual.IsManagerCreated = true; manual.ManualColumnId = 1;
        var accepted = Offer(recipient, schedule, slot); accepted.Status = ShiftSwapStatus.Accepted; accepted.AcceptedAtUtc = Now; accepted.RequestKind = ShiftSwapRequestKind.Exchange;
        var group = new AvailabilityGroupModel { Name = "Push", Year = 2026, Month = 10, PublicationStatus = AvailabilityPublicationStatus.Public,
            VisibleFromUtc = Now.AddMinutes(-2), VisibleToUtc = Now.AddHours(1), Members = [new() { EmployeeId = recipient }] };
        db.AddRange(ordinary, manual, accepted, group);
        await db.SaveChangesAsync();
        var candidates = await Source(db).GetCurrentAsync(recipient, Now, default);
        using var scheduleDto = JsonDocument.Parse(JsonSerializer.Serialize(new WebApi.Contracts.EmployeeSchedules.EmployeeScheduleDto
        { Id = schedule.Id, PublishedAtUtc = schedule.PublishedAtUtc }, new Microsoft.AspNetCore.Mvc.JsonOptions().JsonSerializerOptions));
        var timestamp = scheduleDto.RootElement.GetProperty("publishedAtUtc").GetString();
        var visible = JsonSerializer.Serialize(group.PublishedAtUtc, new JsonSerializerOptions(JsonSerializerDefaults.Web)).Trim('"');
        Assert.Equal(5, candidates.Count);
        Assert.All(candidates, x => { Assert.True(x.Title.EnumerateRunes().Count() <= 45); Assert.True(x.Body.EnumerateRunes().Count() <= 90); });
        Assert.Contains(candidates, x => x.Title == (language == "uk" ? "Новий графік" : language == "pl" ? "Nowy grafik" : "New schedule"));
        Assert.Contains(candidates, x => x.Title == (language == "uk" ? "Подання доступності відкрито" : language == "pl" ? "Dostępność otwarta" : "Availability is open"));
        Assert.Contains(candidates, x => x.Title == (language == "uk" ? "Доступна заміна зміни" : language == "pl" ? "Dostępna zamiana zmiany" : "Shift swap available"));
        Assert.Contains(candidates, x => x.Title == (language == "uk" ? "Вільна зміна" : language == "pl" ? "Zmiana do przejęcia" : "Open shift"));
        Assert.Contains(candidates, x => x.Title == (language == "uk" ? "Зміну прийнято" : language == "pl" ? "Zmiana przyjęta" : "Shift accepted"));
        Assert.Contains(candidates, x => x.NotificationId == $"schedule-public:{schedule.Id}:{timestamp}");
        Assert.Contains(candidates, x => x.NotificationId == $"availability-public:{group.Id}:published:{visible}");
        Assert.Contains(candidates, x => x.NotificationId == $"swap-public:{ordinary.Id}" && x.Url == $"/swap?swapId={ordinary.Id}");
        Assert.Contains(candidates, x => x.NotificationId == $"open-shift:{manual.Id}");
        Assert.Contains(candidates, x => x.NotificationId == $"swap-accepted:{accepted.Id}");
        using var contract = JsonDocument.Parse(await File.ReadAllTextAsync(Path.Combine(AppContext.BaseDirectory, "notificationContract.fixture.json")));
        Assert.Equal(contract.RootElement.GetProperty("ids").EnumerateArray().Select(x => x.GetString()),
            candidates.Select(x => x.NotificationId).Order(StringComparer.Ordinal));
        Assert.Equal(Now, contract.RootElement.GetProperty("nowUtc").GetDateTimeOffset());
        Assert.Equal(EmployeeNotificationRetention.Duration.TotalDays, contract.RootElement.GetProperty("retentionDays").GetInt32());
        Assert.DoesNotContain(await Source(db).GetCurrentAsync(owner, Now, default), x => x.NotificationId == $"swap-public:{ordinary.Id}" || x.NotificationId == $"swap-accepted:{accepted.Id}");
        Assert.Empty(await Source(db).GetCurrentAsync(999, Now, default));
        ordinary.Visibility = ShiftSwapVisibility.Private; ordinary.TargetEmployeeId = owner;
        manual.ScheduleSlotId = null;
        group.VisibleFromUtc = Now.AddMinutes(1);
        schedule.PublicationStatus = SchedulePublicationStatus.Private;
        await db.SaveChangesAsync();
        Assert.Empty(await Source(db).GetCurrentAsync(recipient, Now, default));
    }

    [Theory]
    [InlineData("en")]
    [InlineData("pl")]
    [InlineData("uk")]
    public async Task CorrectionDecisionsUseDecisionTimeAndMatchInboxCopy(string language)
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext(new FixedClock());
        var (owner, recipient, schedule, _) = await Seed(db);
        schedule.Name = "October"; schedule.Year = 2026; schedule.Month = 10;
        db.Add(new EmployeeAccountModel { EmployeeId = recipient, Username = "corrections", PasswordHash = "hash", Language = language });
        db.AddRange(
            Request(1, recipient, 2, ShiftCorrectionStatus.Approved, Now.AddMinutes(-1)),
            Request(2, recipient, 3, ShiftCorrectionStatus.Rejected, Now, remove: true),
            Request(3, owner, 4, ShiftCorrectionStatus.Approved, Now),
            Request(4, recipient, 5, ShiftCorrectionStatus.Cancelled, null),
            Request(5, recipient, 6, ShiftCorrectionStatus.Approved, null),
            Request(6, recipient, 7, ShiftCorrectionStatus.Rejected, Now.AddDays(-5)));
        await db.SaveChangesAsync();
        using var contract = JsonDocument.Parse(await File.ReadAllTextAsync(Path.Combine(AppContext.BaseDirectory, "notificationContract.fixture.json")));
        var decisions = (await Source(db).GetCurrentAsync(recipient, Now, default))
            .Where(item => item.NotificationId.StartsWith("correction-", StringComparison.Ordinal))
            .OrderBy(item => item.NotificationId, StringComparer.Ordinal).ToArray();
        Assert.Equal(2, decisions.Length);
        foreach (var (fixture, item) in contract.RootElement.GetProperty("correctionDecisions")
            .GetProperty(language).EnumerateArray().Zip(decisions))
        {
            Assert.Equal(fixture.GetProperty("id").GetString(), item.NotificationId);
            Assert.Equal(fixture.GetProperty("title").GetString(), item.Title);
            Assert.Equal(fixture.GetProperty("body").GetString(), item.Body);
            Assert.Equal("/schedule", item.Url);
            Assert.Equal("schedule", item.Tone);
        }

        ShiftCorrectionRequestModel Request(int id, int employee, int day, ShiftCorrectionStatus status,
            DateTimeOffset? reviewed, bool remove = false) => new()
        {
            Id = id, ScheduleId = schedule.Id, EmployeeId = employee, DayOfMonth = day, Status = status,
            CreatedAtUtc = Now.AddMonths(-1), ReviewedAtUtc = reviewed,
            CancelledAtUtc = status == ShiftCorrectionStatus.Cancelled ? Now : null,
            Operation = remove ? ShiftCorrectionOperation.RemoveShift : ShiftCorrectionOperation.ChangeTimes,
            RemovalSnapshotJson = remove ? """{"ContainerId":1,"Year":2026,"Month":10,"Shifts":[]}""" : null,
            RequestedFromTime = remove ? null : "08:00", RequestedToTime = remove ? null : "16:00",
        };
    }

    [Fact]
    public async Task Availability_WaitsForStartAndRetainsClosedFormsUntilRetentionExpires()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext(new FixedClock());
        var (_, recipient, _, _) = await Seed(db);
        var group = new AvailabilityGroupModel { Name = "Future", Year = 2026, Month = 10, PublicationStatus = AvailabilityPublicationStatus.Public,
            VisibleFromUtc = Now.AddSeconds(30), VisibleToUtc = Now.AddHours(1), Members = [new() { EmployeeId = recipient }] };
        db.Add(group); await db.SaveChangesAsync();
        Assert.DoesNotContain(await Source(db).GetCurrentAsync(recipient, Now, default), x => x.Tone == "availability");
        Assert.Contains(await Source(db).GetCurrentAsync(recipient, Now.AddSeconds(30), default), x => x.Tone == "availability");
        Assert.Contains(await Source(db).GetCurrentAsync(recipient, Now.AddHours(2), default), x => x.Tone == "availability" && x.Title == "Availability closed");
        Assert.DoesNotContain(await Source(db).GetCurrentAsync(recipient, Now.AddDays(5).AddSeconds(30), default), x => x.Tone == "availability");
        group.PublicationStatus = AvailabilityPublicationStatus.Private; await db.SaveChangesAsync();
        Assert.DoesNotContain(await Source(db).GetCurrentAsync(recipient, Now.AddMinutes(1), default), x => x.Tone == "availability");
    }

    [Fact]
    public async Task RetentionAndCap_ExcludeBoundaryAndCancellation()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext(new FixedClock());
        var (owner, recipient, schedule, slot) = await Seed(db);
        for (var i = 0; i < 85; i++)
        {
            var nextSlot = TestDataFactory.CreateDalSlot(schedule.Id, 2, i + 1, owner, $"{i / 60:D2}:{i % 60:D2}", "16:00");
            var offer = Offer(owner, schedule, slot); offer.ScheduleSlot = nextSlot; db.Add(offer);
        }
        var old = Offer(owner, schedule, slot); old.CreatedAtUtc = Now.AddDays(-5); db.Add(old);
        var cancelled = Offer(owner, schedule, slot); cancelled.Status = ShiftSwapStatus.Cancelled; db.Add(cancelled);
        await db.SaveChangesAsync();
        var candidates = await Source(db).GetCurrentAsync(recipient, Now, default);
        Assert.Equal(80, candidates.Count);
        Assert.DoesNotContain(candidates, x => x.NotificationId == $"swap-public:{old.Id}" || x.NotificationId == $"swap-public:{cancelled.Id}");
        Assert.Equal(candidates.Count, candidates.DistinctBy(x => x.NotificationId).Count());
    }

    [Fact]
    public async Task PublicationMembershipAndInbox_UseRealEligibilityAndPreserveMetadataOnPartialUpdates()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        var clock = new FixedClock();
        await using var db = database.CreateContext(clock);
        var (owner, recipient, _, _) = await Seed(db);
        var group = new AvailabilityGroupModel { Name = "November", Year = 2026, Month = 11,
            VisibleFromUtc = Now.AddHours(-3), VisibleToUtc = Now.AddHours(1), Members = [new() { EmployeeId = recipient }] };
        db.Add(group); await db.SaveChangesAsync();
        Assert.Null(group.PublishedAtUtc);
        Assert.DoesNotContain(await Source(db).GetCurrentAsync(recipient, Now, default), x => x.Tone == "availability");
        group.PublicationStatus = AvailabilityPublicationStatus.Public;
        await db.SaveChangesAsync();
        var candidate = Assert.Single(await Source(db).GetCurrentAsync(recipient, Now, default), x => x.Tone == "availability");
        Assert.Equal(Now, candidate.OccurredAtUtc);
        var service = new BusinessLogicLayer.Services.AvailabilityGroupService(
            new DataAccessLayer.Repositories.AvailabilityGroupRepository(db),
            new DataAccessLayer.Repositories.AvailabilityGroupMemberRepository(db),
            new DataAccessLayer.Repositories.AvailabilityGroupDayRepository(db));
        var inbox = Assert.Single(await service.GetPublishedForEmployeeAsync(recipient, Now));
        Assert.Equal(candidate.OccurredAtUtc, inbox.NotificationOccurredAtUtc);
        Assert.Equal(group.PublishedAtUtc, inbox.PublishedAtUtc);
        Assert.Equal(candidate.NotificationId, inbox.NotificationId);
        clock.Value = Now.AddMinutes(5);
        await service.UpdateAsync(new() { Id = group.Id, Name = "Renamed", Year = 2026, Month = 11,
            PublicationStatus = BusinessLogicLayer.Contracts.Enums.AvailabilityPublicationStatus.Public,
            VisibleFromUtc = Now.AddHours(-2), VisibleToUtc = Now.AddHours(1) });
        var edited = Assert.Single(await Source(db).GetCurrentAsync(recipient, clock.Value, default), x => x.Tone == "availability");
        Assert.Equal(candidate.NotificationId, edited.NotificationId);
        Assert.Equal(candidate.OccurredAtUtc, edited.OccurredAtUtc);
        db.ChangeTracker.Clear();
        group = await db.AvailabilityGroups.Include(x => x.Members).SingleAsync(x => x.Id == group.Id);
        group.Members.Add(new() { EmployeeId = owner }); await db.SaveChangesAsync();
        var added = Assert.Single(await Source(db).GetCurrentAsync(owner, clock.Value, default), x => x.Tone == "availability");
        Assert.Equal(clock.Value, added.OccurredAtUtc);
        db.Remove(group.Members.Single(x => x.EmployeeId == recipient)); await db.SaveChangesAsync();
        Assert.DoesNotContain(await Source(db).GetCurrentAsync(recipient, clock.Value, default), x => x.Tone == "availability");
        group.PublicationStatus = AvailabilityPublicationStatus.Private; await db.SaveChangesAsync();
        Assert.DoesNotContain(await Source(db).GetCurrentAsync(owner, clock.Value, default), x => x.Tone == "availability");
        clock.Value = Now.AddMinutes(10);
        group.PublicationStatus = AvailabilityPublicationStatus.Public; await db.SaveChangesAsync();
        var republished = Assert.Single(await Source(db).GetCurrentAsync(owner, clock.Value, default), x => x.Tone == "availability");
        Assert.NotEqual(candidate.NotificationId, republished.NotificationId);
        Assert.Equal(clock.Value, republished.OccurredAtUtc);
    }

    [Fact]
    public async Task ScheduledPublication_CanBeRescheduledBeforeVisibility_WithoutRenewingAnExistingEvent()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        var clock = new FixedClock(); await using var db = database.CreateContext(clock);
        var (_, recipient, _, _) = await Seed(db);
        var group = new AvailabilityGroupModel { Name = "Future", Year = 2026, Month = 11, PublicationStatus = AvailabilityPublicationStatus.Public,
            VisibleFromUtc = Now.AddHours(1), Members = [new() { EmployeeId = recipient }] };
        db.Add(group); await db.SaveChangesAsync();
        clock.Value = Now.AddMinutes(5); group.VisibleFromUtc = Now.AddHours(2); await db.SaveChangesAsync();
        Assert.DoesNotContain(await Source(db).GetCurrentAsync(recipient, Now.AddHours(1), default), x => x.Tone == "availability");
        var candidate = Assert.Single(await Source(db).GetCurrentAsync(recipient, Now.AddHours(2), default), x => x.Tone == "availability");
        Assert.Equal(Now.AddHours(2), candidate.OccurredAtUtc);
        clock.Value = Now.AddHours(3); group.VisibleFromUtc = Now.AddHours(4); await db.SaveChangesAsync();
        var unchanged = Assert.Single(await Source(db).GetCurrentAsync(recipient, Now.AddHours(4), default), x => x.Tone == "availability");
        Assert.Equal(candidate.NotificationId, unchanged.NotificationId);
        Assert.Equal(candidate.OccurredAtUtc, unchanged.OccurredAtUtc);
    }

    [Fact]
    public async Task Migration_PreservesLegacyDataAndReadIds_WithoutReplayingUnknownPublications()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext(new FixedClock());
        var (_, recipient, _, _) = await Seed(db);
        var migrator = db.GetService<IMigrator>();
        await migrator.MigrateAsync("20261019144937_AddEmployeeWebPush");
        var now = DateTimeOffset.UtcNow;
        var past = now.AddHours(-1); var future = now.AddHours(1);
        await db.Database.ExecuteSqlInterpolatedAsync($"""
            INSERT INTO availability_group (id, name, year, month, publication_status, visible_from_utc)
            VALUES (100, 'Existing visible', 2026, 11, 'Public', {past}), (101, 'Existing scheduled', 2026, 11, 'Public', {future});
            """);
        await db.Database.ExecuteSqlInterpolatedAsync($"""
            INSERT INTO availability_group_member (availability_group_id, employee_id, display_order)
            VALUES (100, {recipient}, 0), (101, {recipient}, 1);
            """);
        var legacyId = $"availability-public:100:{past:O}";
        db.Add(new EmployeeNotificationReadModel { EmployeeId = recipient, NotificationId = legacyId, ReadAtUtc = now });
        db.Add(new EmployeePushSubscriptionModel { EmployeeId = recipient, Endpoint = "https://fcm.googleapis.com/send/existing",
            P256dh = "existing-key", Auth = "existing-auth", CreatedAtUtc = now.AddDays(-1), UpdatedAtUtc = now });
        await db.SaveChangesAsync();
        await migrator.MigrateAsync(); db.ChangeTracker.Clear();
        Assert.False(db.Database.HasPendingModelChanges());
        var old = await db.AvailabilityGroups.Include(x => x.Members).SingleAsync(x => x.Id == 100);
        Assert.Null(old.PublishedAtUtc); Assert.Null(old.NotificationAvailableAtUtc); Assert.Null(Assert.Single(old.Members).JoinedAtUtc);
        var scheduled = await db.AvailabilityGroups.SingleAsync(x => x.Id == 101);
        Assert.Null(scheduled.PublishedAtUtc); Assert.Equal(future, scheduled.NotificationAvailableAtUtc);
        Assert.DoesNotContain(await Source(db).GetCurrentAsync(recipient, now, default), x => x.Tone == "availability");
        var candidate = Assert.Single(await Source(db).GetCurrentAsync(recipient, future, default), x => x.Tone == "availability");
        Assert.Equal(future, candidate.OccurredAtUtc);
        Assert.Equal($"availability-public:101:{JsonSerializer.Serialize(future, new JsonSerializerOptions(JsonSerializerDefaults.Web)).Trim('"')}", candidate.NotificationId);
        Assert.Equal(legacyId, (await db.EmployeeNotificationReads.SingleAsync()).NotificationId);
        Assert.Equal("existing-key", (await db.EmployeePushSubscriptions.SingleAsync()).P256dh);
        var idBeforeEdit = AvailabilityNotificationTiming.Id(scheduled);
        var occurredBeforeEdit = AvailabilityNotificationTiming.OccurredAt(old, Assert.Single(old.Members));
        old.VisibleFromUtc = now.AddHours(2); scheduled.VisibleFromUtc = now.AddHours(3);
        await db.SaveChangesAsync();
        Assert.Equal(idBeforeEdit, AvailabilityNotificationTiming.Id(scheduled));
        Assert.Equal(occurredBeforeEdit, AvailabilityNotificationTiming.OccurredAt(old, Assert.Single(old.Members)));
    }

    [Fact]
    public async Task LegacyRowsStillCountTowardTheInboxCap_WithoutBackfillingThemOrSendingRowsOutsideTheInbox()
    {
        await using var database = await SqliteTestDatabase.CreateAsync();
        await using var db = database.CreateContext(new FixedClock());
        var (owner, recipient, schedule, slot) = await Seed(db);
        db.Add(Offer(owner, schedule, slot));
        for (var i = 0; i < 80; i++) db.Add(new AvailabilityGroupModel
        {
            Name = $"Legacy {i}", Year = 2026, Month = 11, PublicationStatus = AvailabilityPublicationStatus.Public,
            VisibleFromUtc = Now.AddSeconds(-1), Members = [new() { EmployeeId = recipient }]
        });
        await db.SaveChangesAsync();
        await db.AvailabilityGroups.ExecuteUpdateAsync(x => x.SetProperty(g => g.PublishedAtUtc, (DateTimeOffset?)null)
            .SetProperty(g => g.NotificationAvailableAtUtc, (DateTimeOffset?)null)
            .SetProperty(g => g.NotificationLegacyVisibleFromUtc, Now.AddSeconds(-1)));
        await db.AvailabilityGroupMembers.ExecuteUpdateAsync(x => x.SetProperty(m => m.JoinedAtUtc, (DateTimeOffset?)null));
        Assert.Empty(await Source(db).GetCurrentAsync(recipient, Now, default));
    }
}
