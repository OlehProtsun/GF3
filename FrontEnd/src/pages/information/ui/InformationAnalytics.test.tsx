import { sample as week } from "../model/activityTestFixture";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { setLanguage } from "@shared/i18n";
import { informationAnalyticsApi } from "../api/informationAnalyticsApi";
import { formatActivityTableInterval, formatAnalyticsBucketDetail, formatAnalyticsRange, validActivityRange } from "../model/informationAnalytics";
import { InformationAnalytics } from "./InformationAnalytics";

const container = () => within(screen.getByRole("region", { name: "App Activity" }));
function renderAnalytics() {
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <InformationAnalytics identity="test" system={true} />
  </QueryClientProvider>);
}

const comparisonQuality={visits:"complete",medianSeconds:null,totalSeconds:"recorded",swaps:"complete",corrections:null} as const;
async function calendarDate(user:ReturnType<typeof userEvent.setup>,label:"From"|"Through",name:RegExp) {
  const dialog=within(screen.getByRole("dialog",{name:"Date range",exact:true}));
  await user.click(dialog.getByRole("button",{name:label,exact:true}));
  const calendar=within(dialog.getByRole("dialog",{name:label+" picker",exact:true}));
  await user.click(calendar.getByRole("button",{name}));
  await user.click(calendar.getByRole("button",{name:"Done",exact:true}));
}

beforeEach(() => setLanguage("en"));
afterEach(() => vi.restoreAllMocks());

test("uses Warsaw calendar labels and does not include the exclusive next midnight", () => {
  expect(formatAnalyticsRange(week)).toMatch(/7\s*[–-]\s*13 December 2026/);
  expect(formatAnalyticsRange({ ...week, fromUtc: "2026-03-28T23:00:00Z", toUtc: "2026-03-29T22:00:00Z" })).toBe("29 March 2026");
  expect(formatAnalyticsRange({ ...week, fromUtc: null })).toBeNull();
});

test("shows sourced metrics and rankings, with the selected period independently fetched", async () => {
  const mock = vi.spyOn(informationAnalyticsApi, "read").mockImplementation(async ({period}) =>
    period === "week" ? week : { ...week, period, metrics:{...week.metrics,visits:23,medianSeconds:null,measuredSessions:0}, mostVisits:[] });
  const user = userEvent.setup();
  renderAnalytics();
  expect(await container().findByText("8 min 40 s", { selector: "dd > span" })).toBeVisible();
  expect(container().getByRole("button", { name: "Week", exact: true })).toHaveAttribute("aria-pressed", "true");
  expect(within(container().getByRole("region", { name: "Most visits" })).getAllByRole("listitem")).toHaveLength(3);
  expect(container().getByText("Alex Morgan")).toHaveAttribute("title","Alex Morgan");
  expect(container().getByText("AM")).toBeVisible();
  expect(container().getByText("#1")).toBeVisible();
  await user.click(container().getByRole("button", { name: "Show all people" }));
  expect(container().getByRole("button",{name:"Show less"})).toHaveAttribute("aria-expanded","true");
  expect(container().getByText("Sam Taylor")).toBeVisible();
  await user.click(container().getByText("Chart data"));
  expect(container().getByRole("table").querySelectorAll("tbody tr")).toHaveLength(2);
  await user.click(container().getByRole("button", { name: "Day", exact: true }));
  expect(mock).toHaveBeenLastCalledWith({period:"day"}, expect.anything());
  expect(await container().findByText("23", { exact: true })).toBeVisible();
  expect(container().queryByText("Sam Taylor")).not.toBeInTheDocument();
  expect(container().getByText("No measured sessions in this period.")).toBeVisible();
  expect(container().getByRole("button", { name: "Day", exact: true })).toHaveAttribute("aria-pressed", "true");
});

test("does not turn a missing session measurement or an unrecorded visit history into zero", async () => {
  vi.spyOn(informationAnalyticsApi, "read").mockResolvedValue({
    ...week, metrics:{...week.metrics,visits:null,medianSeconds:null,measuredSessions:0}, mostVisits:[], series:[],
    coverage:{...week.coverage,isPartial:true},
  });
  renderAnalytics();
  expect(await container().findByText("No measured sessions in this period.")).toBeVisible();
  expect(container().getByText("Recorded visits").parentElement?.querySelector("dd")).toHaveTextContent("Not available");
  expect(container().getByText("Median session", {selector:"dt"}).parentElement?.querySelector("dd")).toHaveTextContent("Not available");
  expect(container().getByText("Swap actions").parentElement?.querySelector("dd")).toHaveTextContent("3");
  expect(container().getByText("Recording covers only part of this period.")).toBeVisible();
});

test("isolates an analytics error and allows retry", async () => {
  const mock = vi.spyOn(informationAnalyticsApi, "read").mockRejectedValueOnce(new Error("offline")).mockResolvedValue(week);
  const user = userEvent.setup();
  renderAnalytics();
  expect(await container().findByRole("alert")).toHaveTextContent("Could not load activity summary.");
  await user.click(container().getByRole("button", { name: "Retry" }));
  expect(await container().findByText("Alex Morgan")).toBeVisible();
  expect(mock).toHaveBeenCalledTimes(2);
});

test("formats the real Warsaw hour interval, including repeated autumn hours and calendar days", () => {
  const hour = { fromUtc: "2026-12-12T23:00:00Z", toUtc: "2026-12-13T00:00:00Z", visits: 0 };
  expect(formatAnalyticsBucketDetail(hour, "day", "Europe/Warsaw"))
    .toEqual({ date: "13 December 2026", time: "00:00 – 01:00" });
  expect(formatAnalyticsBucketDetail(hour, "all", "Europe/Warsaw")).toEqual({ date: "December 2026" });
  const autumn = { fromUtc: "2026-10-25T00:00:00Z", toUtc: "2026-10-25T01:00:00Z", visits: 2 };
  const time = formatAnalyticsBucketDetail(autumn, "day", "Europe/Warsaw").time;
  const [first, second] = time!.split(" – ");
  expect(first).toContain("02:00");
  expect(second).toContain("02:00");
  expect(first).not.toEqual(second);
});

test("supports keyboard chart exploration, shows a measured zero, and resets when changing period", async () => {
  vi.spyOn(informationAnalyticsApi,"read").mockImplementation(async ({period})=>({...week,period}));
  const user = userEvent.setup();
  renderAnalytics();
  const chart = await container().findByRole("group", { name: "Activity trends" });
  chart.focus();
  expect((await container().findByRole("tooltip")).querySelector("time")).toHaveAttribute("title","7 December 2026");
  expect(container().getByRole("tooltip")).toHaveTextContent("Visits0");
  await user.keyboard("{ArrowRight}");
  expect(container().getByRole("tooltip").querySelector("time")).toHaveAttribute("title","8 December 2026");
  expect(container().getByRole("tooltip")).toHaveTextContent("Visits9");
  await user.keyboard("{Home}");
  expect(container().getByRole("tooltip")).toHaveTextContent("Visits0");
  await user.keyboard("{End}");
  expect(container().getByRole("tooltip")).toHaveTextContent("Visits9");
  await user.keyboard("{Escape}");
  expect(container().queryByRole("tooltip")).not.toBeInTheDocument();
  expect(chart).toHaveFocus();
  await user.keyboard("{ArrowRight}");
  expect(container().getByRole("tooltip")).toHaveTextContent("Visits0");
  await user.click(container().getByRole("button", { name: "Day", exact: true }));
  expect(await container().findByRole("group", { name: "Activity trends" })).toBeVisible();
  expect(container().queryByRole("tooltip")).not.toBeInTheDocument();
});

test("independent chart switches preserve zero while missing durations leave a gap",async()=>{
  vi.spyOn(informationAnalyticsApi,"read").mockResolvedValue(week);
  const user=userEvent.setup();renderAnalytics();
  const chart=await container().findByRole("group",{name:"Activity trends"}); chart.focus();
  expect(await container().findByRole("tooltip")).toHaveTextContent("Median sessionNot available");
  for (const name of ["Visits","Swaps","Corrections"]) await user.click(container().getByRole("checkbox",{name}));
  expect(chart.querySelectorAll("g[data-series]")).toHaveLength(1);
  expect(chart.querySelector("g[data-series=medianSeconds] path")?.getAttribute("d")).not.toMatch(/[CL]/);
  await user.click(container().getByRole("checkbox",{name:"Median session"}));
  expect(container().getByText("Select a series to view the chart.")).toBeVisible();
});
test("custom inclusive dates picked in the GF calendar are shared by summary/PDF and retained",async()=>{
  const read=vi.spyOn(informationAnalyticsApi,"read").mockImplementation(async ({period})=>({...week,period}));
  const pdf=vi.spyOn(informationAnalyticsApi,"pdf").mockRejectedValue(new Error("offline"));
  const user=userEvent.setup();renderAnalytics();await container().findByText("Schedule modifications");
  await user.click(container().getByRole("button",{name:"Date range"}));
  await calendarDate(user,"From",/\b8 December 2026$/);
  await calendarDate(user,"Through",/\b10 December 2026$/);
  expect(read).toHaveBeenCalledTimes(1);
  await user.click(within(screen.getByRole("dialog",{name:"Date range",exact:true})).getByRole("button",{name:"Apply"}));
  const custom={period:"custom",from:"2026-12-08",to:"2026-12-10"};
  expect(read).toHaveBeenLastCalledWith(custom,expect.anything());
  await user.click(container().getByRole("button",{name:"Export PDF"}));
  expect(pdf).toHaveBeenCalledWith(custom,expect.anything());
  expect(await container().findByRole("alert")).toHaveTextContent("Could not export PDF.");
  await user.click(container().getByRole("button",{name:"Date range"}));
  const dialog=within(screen.getByRole("dialog",{name:"Date range",exact:true}));
  expect(dialog.getByRole("button",{name:"From",exact:true})).toHaveTextContent(/Dec 8, 2026/);
  await user.click(dialog.getByRole("button",{name:"Cancel"}));
  expect(screen.queryByRole("dialog",{name:"Date range",exact:true})).not.toBeInTheDocument();
  expect(read).toHaveBeenCalledTimes(2);
});

test("custom one-day buckets use Warsaw hours rather than repeating a calendar date", async()=>{
  vi.spyOn(informationAnalyticsApi,"read").mockImplementation(async ({period})=>({...week,period,
    fromUtc:"2026-03-28T23:00:00Z",toUtc:"2026-03-29T22:00:00Z",series:[
      {...week.series[0],fromUtc:"2026-03-29T00:00:00Z",toUtc:"2026-03-29T01:00:00Z"},
      {...week.series[1],fromUtc:"2026-03-29T01:00:00Z",toUtc:"2026-03-29T02:00:00Z"}]}));
  const user=userEvent.setup();renderAnalytics();await container().findByText("Schedule modifications");
  await user.click(container().getByRole("button",{name:"Date range"}));
  await user.click(within(screen.getByRole("dialog",{name:"Date range",exact:true})).getByRole("button",{name:"Apply"}));
  const chart=await container().findByRole("group",{name:"Activity trends"});
  chart.focus();const tip=await container().findByRole("tooltip");
  expect(tip.querySelector("time")?.textContent).toMatch(/01:00.*03:00/);
});

test("rejects overlong, reversed, invalid calendar or future ranges",()=>{
  expect(validActivityRange("2025-01-01","2026-01-02","2026-12-18")).toBe(false);
  expect(validActivityRange("2026-03-29","2026-03-28","2026-12-18")).toBe(false);
  expect(validActivityRange("2026-02-31","2026-03-04","2026-12-18")).toBe(false);
  expect(validActivityRange("2026-12-18","2026-12-19","2026-12-18")).toBe(false);
  expect(validActivityRange("2025-12-18","2026-12-18","2026-12-18")).toBe(true);
});

test("Year and All time distinguish exact comparison windows and recorded evidence from the lifetime totals",async()=>{
  const query=vi.spyOn(informationAnalyticsApi,"read").mockImplementation(async ({period})=>{
    if(period==="week")return week;
    const all=period==="all";
    const metrics={...week.metrics,visits:all?915:1915,totalSeconds:all?36000:144000};
    const recent={...metrics,visits:27,totalSeconds:660};
    return {...week,period,metrics,comparison:{
      fromUtc:all?"2026-11-17T23:00:00Z":"2025-12-31T23:00:00Z",
      toUtc:all?"2026-12-17T23:00:00Z":"2026-12-18T19:45:00Z",
      previousFromUtc:all?"2026-10-18T22:00:00Z":"2024-12-31T23:00:00Z",
      previousToUtc:all?"2026-11-17T23:00:00Z":"2025-12-18T19:45:00Z",
      metrics:all?recent:metrics,changePercent:week.changePercent,quality:comparisonQuality,
    }};
  });
  const user=userEvent.setup();renderAnalytics();await container().findByText("Schedule modifications");
  await user.click(container().getByRole("button",{name:"Year",exact:true}));
  expect(query).toHaveBeenLastCalledWith({period:"year"},expect.anything());
  expect(await container().findByText("Compared with previous year")).toBeVisible();
  expect(container().getByText(/2025.*20:45/)).toBeVisible();
  expect(container().getByText("Some changes are based on recorded data only.")).toBeVisible();
  await user.click(container().getByRole("button",{name:"All time",exact:true}));
  const aside=within(await container().findByRole("complementary"));
  expect(aside.getByText("Recent trend · 30 days")).toBeVisible();
  expect(aside.getByText(/Last 30 completed days:.*18 Nov.*17 Dec/)).toBeVisible();
  expect(aside.getByText(/Previous 30 days:.*19 Oct.*17 Nov/)).toBeVisible();
  expect(aside.getByText("27",{exact:true})).toBeVisible();
  expect(aside.getByText("All time: 915",{exact:true})).toBeVisible();
  expect(aside.getByText("11 min 0 s",{exact:true})).toBeVisible();
  const total=container().getByRole("heading",{name:"Total active time"}).parentElement!;
  expect(within(total).getByText("10 h 0 min",{exact:true})).toBeVisible();
  expect(within(total).queryByText(/%/)).toBeNull();
});
const outcomeValue=(breakdown:HTMLElement,label:string)=>within(breakdown).getByText(label,{selector:"dt",exact:true})
  .parentElement?.querySelector("dd");

test("shows sourced workflow outcomes, preserving zero and not inventing unmeasured outcomes",async()=>{
  vi.spyOn(informationAnalyticsApi,"read").mockResolvedValue({...week,metrics:{...week.metrics,
    swapPublished:8,swapAccepted:0,swapRejectedOrCancelled:null,
    correctionAccepted:4,correctionRejectedOrCancelled:2
  }});
  renderAnalytics();
  const swaps=await container().findByLabelText("Swap action breakdown");
  const corrections=container().getByLabelText("Correction action breakdown");
  expect(outcomeValue(swaps,"Offers published")).toHaveTextContent(/^8$/);
  expect(outcomeValue(swaps,"Accepted")).toHaveTextContent(/^0$/);
  expect(outcomeValue(swaps,"Rejected / cancelled")).toHaveTextContent(/^Not available$/);
  expect(outcomeValue(corrections,"Accepted")).toHaveTextContent(/^4$/);
  expect(outcomeValue(corrections,"Rejected / cancelled")).toHaveTextContent(/^2$/);
  expect(within(corrections).queryByText("Offers published")).not.toBeInTheDocument();
});

test("outcomes follow the card's comparable window, never lifetime or a wider selected period",async()=>{
  const metrics={...week.metrics,swaps:99,corrections:73,swapPublished:45,swapAccepted:29,correctionAccepted:31};
  vi.spyOn(informationAnalyticsApi,"read").mockImplementation(async ({period})=>({...week,period,metrics,
    comparison:period==="day"?null:{
      fromUtc:"2026-11-17T23:00:00Z",toUtc:"2026-12-17T23:00:00Z",
      previousFromUtc:"2026-10-18T22:00:00Z",previousToUtc:"2026-11-17T23:00:00Z",
      metrics:{...week.metrics,swaps:17,corrections:9,swapPublished:7,swapAccepted:3,swapRejectedOrCancelled:2,
        correctionAccepted:4,correctionRejectedOrCancelled:1},
      changePercent:week.changePercent,quality:comparisonQuality
    }
  }));
  const user=userEvent.setup();renderAnalytics();
  let swaps=await container().findByLabelText("Swap action breakdown");
  expect(outcomeValue(swaps,"Offers published")).toHaveTextContent(/^7$/);
  expect(container().getByText("Selected period: 99")).toBeVisible();

  await user.click(container().getByRole("button",{name:"All time",exact:true}));
  expect(await container().findByText("All time: 99")).toBeVisible();
  swaps=container().getByLabelText("Swap action breakdown");
  expect(outcomeValue(swaps,"Offers published")).toHaveTextContent(/^7$/);
  expect(outcomeValue(swaps,"Accepted")).toHaveTextContent(/^3$/);
  expect(outcomeValue(container().getByLabelText("Correction action breakdown"),"Accepted")).toHaveTextContent(/^4$/);

  await user.click(container().getByRole("button",{name:"Day",exact:true}));
  swaps=await container().findByLabelText("Swap action breakdown");
  expect(outcomeValue(swaps,"Offers published")).toHaveTextContent(/^45$/);
  expect(outcomeValue(swaps,"Rejected / cancelled")).toHaveTextContent(/^Not available$/);
});

test.each([
  ["pl","Szczegóły działań przy zamianach","Wystawiono","Zaakceptowano","Odrzucono / anulowano"],
  ["uk","Розподіл дій з обмінами","Опубліковано","Прийнято","Відхилено / скасовано"],
] as const)("localizes the swap action breakdown in %s",async(language,group,published,accepted,closed)=>{
  setLanguage(language);
  vi.spyOn(informationAnalyticsApi,"read").mockResolvedValue({...week,metrics:{...week.metrics,
    swapPublished:8,swapAccepted:7,swapRejectedOrCancelled:2}});
  renderAnalytics();
  const swaps=await screen.findByLabelText(group);
  expect(outcomeValue(swaps,published)).toHaveTextContent(/^8$/);
  expect(outcomeValue(swaps,accepted)).toHaveTextContent(/^7$/);
  expect(outcomeValue(swaps,closed)).toHaveTextContent(/^2$/);
});

test("chart-data expansion preserves all four columns after keyboard toggles hide every series", async()=>{
  vi.spyOn(informationAnalyticsApi,"read").mockResolvedValue(week);
  const user=userEvent.setup();renderAnalytics();
  await user.click(await container().findByText("Chart data"));
  const grid=container().getByRole("region",{name:"Chart intervals"});
  expect(grid).toHaveAttribute("tabindex","0");
  const legend=container().getByRole("group",{name:"Visible series"});
  for(const name of ["Visits","Median session","Swaps","Corrections"]) {
    const checkbox=within(legend).getByRole("checkbox",{name});
    expect(checkbox).toBeChecked();
    checkbox.focus();await user.keyboard(" ");
    expect(checkbox).not.toBeChecked();
    expect(within(grid).getByRole("columnheader",{name,exact:true})).toBeVisible();
  }
  expect(container().getByText("Select a series to view the chart.")).toBeVisible();
  expect(within(grid).getAllByRole("row")).toHaveLength(3);
  expect(within(grid).getByText("8 min 40 s")).toBeVisible();
});

test("data table distinguishes the repeated Warsaw hour and shows the true last cutoff",()=>{
  const zone="Europe/Warsaw",base=week.series[0];
  const format=(fromUtc:string,toUtc:string,hourly=true)=>formatActivityTableInterval({...base,fromUtc,toUtc},zone,hourly);
  expect(format("2026-10-25T00:00:00Z","2026-10-25T01:00:00Z")).toBe("02:00 GMT+2 – 02:00 GMT+1");
  expect(format("2026-10-25T01:00:00Z","2026-10-25T02:00:00Z")).toBe("02:00 GMT+1 – 03:00");
  expect(format("2026-03-29T00:00:00Z","2026-03-29T01:00:00Z")).toBe("01:00 – 03:00");
  expect(format("2026-12-18T19:00:00Z","2026-12-18T19:48:36Z")).toBe("20:00 – 20:48:36");
  expect(format("2026-12-17T23:00:00Z","2026-12-18T19:48:36Z",false)).toBe("18 Dec 2026 · 00:00 – 20:48:36");
  const weekly=format("2026-12-13T23:00:00Z","2026-12-20T23:00:00Z",false);
  expect(weekly).toMatch(/14.*20 December 2026/);
  expect(weekly).not.toContain("21");
});

test("a shortened equivalent window never puts its percentage next to the full selected-period total",async()=>{
  vi.spyOn(informationAnalyticsApi,"read").mockResolvedValue({...week,
    changePercent:{...week.changePercent,totalSeconds:null},
    comparison:{
      fromUtc:week.fromUtc!,toUtc:"2026-12-10T18:45:00Z",
      previousFromUtc:"2026-11-29T23:00:00Z",previousToUtc:"2026-12-03T18:45:00Z",
      changePercent:week.changePercent,quality:comparisonQuality,
      metrics:{...week.metrics,visits:7,totalSeconds:630},
    },
  });
  renderAnalytics();
  expect(await container().findByText(/Comparable current window:.*19:45/)).toBeVisible();
  expect(container().getByText(/Equivalent previous window:.*19:45/)).toBeVisible();
  expect(container().getByText("Selected period: 15")).toBeVisible();
  const total=container().getByRole("heading",{name:"Total active time"}).parentElement!;
  expect(within(total).getByText("52 min 0 s")).toBeVisible();
  expect(within(total).queryByText(/%/)).toBeNull();
});

test("schedule modification comparisons use correct totals and display optional category changes",async()=>{
  const metrics={...week.metrics,scheduleModifications:11};
  const changePercent={...week.changePercent,scheduleModifications:10,automaticModifications:25,manualModifications:-20};
  const quality={...comparisonQuality,scheduleModifications:"complete",automaticModifications:"recorded",manualModifications:"complete"} as const;
  const recent={...metrics,automaticModifications:4,manualModifications:1,scheduleModifications:5};
  vi.spyOn(informationAnalyticsApi,"read").mockImplementation(async ({period})=>({...week,period,metrics,changePercent,
    comparison:{fromUtc:week.fromUtc!,toUtc:week.toUtc,previousFromUtc:week.previousFromUtc!,
      previousToUtc:week.previousToUtc!,metrics:period==="all"?recent:metrics,changePercent,quality},
  }));
  const user=userEvent.setup();renderAnalytics();
  const panel=(await container().findByRole("heading",{name:"Schedule modifications"})).closest("section")!;
  const selected=within(panel);
  expect(selected.getByText("11",{exact:true})).toBeVisible();
  expect(selected.getByText("+10.0%")).toBeVisible();
  expect(selected.getByText("+25.0%")).toHaveAttribute("title","Recorded data only");
  expect(selected.getByText(/20\.0%/)).toBeVisible();
  await user.click(container().getByRole("button",{name:"All time",exact:true}));
  expect(await container().findByRole("heading",{name:"Recent trend · 30 days"})).toBeVisible();
  expect(container().getByText("Recent schedule modifications:",{exact:false}).parentElement).toHaveTextContent(/5.*10\.0%/);
  const all=within(container().getByRole("heading",{name:"Schedule modifications"}).closest("section")!);
  expect(all.getByText("11",{exact:true})).toBeVisible();
  expect(all.queryByText(/%/)).toBeNull();
});

test("unknown prior schedule modifications do not make a positive or zero percentage",async()=>{
  const metrics={...week.metrics,automaticModifications:0,manualModifications:0,scheduleModifications:0};
  vi.spyOn(informationAnalyticsApi,"read").mockResolvedValue({...week,metrics,
    changePercent:{...week.changePercent,scheduleModifications:null,automaticModifications:null,manualModifications:null}});
  renderAnalytics();
  const panel=(await container().findByRole("heading",{name:"Schedule modifications"})).closest("section")!;
  expect(within(panel).getAllByText("0",{exact:true})).toHaveLength(3);
  expect(within(panel).getByLabelText("No comparison")).toBeVisible();
  expect(within(panel).queryByText(/%/)).toBeNull();
});

test("the PDF uses exactly the enabled chart series, including none, while the table remains unchanged",async()=>{
  vi.spyOn(informationAnalyticsApi,"read").mockResolvedValue(week);
  const pdf=vi.spyOn(informationAnalyticsApi,"pdf").mockRejectedValue(new Error("offline"));
  const user=userEvent.setup();renderAnalytics();
  const controls=await container().findByRole("group",{name:"Visible series"});
  const exportPdf=container().getByRole("button",{name:"Export PDF"});
  await user.click(exportPdf);
  expect(pdf).toHaveBeenLastCalledWith({period:"week"},expect.anything());
  await user.click(within(controls).getByRole("checkbox",{name:"Corrections"}));
  await user.click(exportPdf);
  expect(pdf).toHaveBeenLastCalledWith({period:"week"},expect.anything(),["visits","medianSeconds","swaps"]);
  for(const name of ["Visits","Median session","Swaps"]) await user.click(within(controls).getByRole("checkbox",{name}));
  await user.click(exportPdf);
  expect(pdf).toHaveBeenLastCalledWith({period:"week"},expect.anything(),[]);
  await user.click(container().getByText("Chart data"));
  expect(container().getByRole("columnheader",{name:"Corrections"})).toBeVisible();
  expect(container().getByRole("columnheader",{name:"Visits"})).toBeVisible();
});
