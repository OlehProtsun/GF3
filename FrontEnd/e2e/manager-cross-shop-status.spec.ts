import { mockManagerPresence } from "./fixtures/managerPresence";
import { expect,test } from "@playwright/test";

test("the schedule matrix keeps full cross-shop text beside all status badges",async({page,isMobile},testInfo)=>{
  await page.setViewportSize({width:isMobile?390:1440,height:840});
  await page.goto("/e2e/fixtures/viewport.html?case=matrixRelatedStatus");
  const matrix=page.getByRole("main",{name:"Schedule with related shops"});
  const cell=(day:number)=>matrix.locator(`[data-cell-key="1:${day}"]`);
  for(const [day,shops,time,icons] of [
    [1,"F31","09:00 - 15:00",1], [2,"F31, F32","15:00 - 20:00",1], [3,"F32","09:00 - 15:00",1],
    [4,"F31, F32, East warehouse and service desk","09:00 - 15:00",3],
  ] as const){
    const target=cell(day);
    await expect(target.locator("[data-matrix-related-schedules]")).toHaveText(shops);
    await expect(target.locator("[data-matrix-shift-label]")).toContainText(time);
    await expect(target.locator("[data-matrix-status-control]")).toHaveCount(icons);
    expect(await target.evaluate(node=>{
      const boundary=node.getBoundingClientRect();
      const names=node.querySelector("[data-matrix-related-schedules]")!.getBoundingClientRect();
      const shift=node.querySelector("[data-matrix-shift-label]")!.getBoundingClientRect();
      const badge=node.querySelector("[data-matrix-status-control]:last-child")!.getBoundingClientRect();
      return shift.left>=badge.right+2&&names.left>=shift.right-1&&names.right<=boundary.right+1&&names.top>=boundary.top-1&&names.bottom<=boundary.bottom+1;
    })).toBe(true);
  }
  await expect(cell(5).locator("[data-matrix-related-schedules]")).toHaveCount(0);
  expect((await cell(1).boundingBox())!.height).toBeLessThanOrEqual((await cell(5).boundingBox())!.height+1);
  // Only space actually occupied by a badge may change the clipping width, not text style or baseline.
  for(const [withBadge,withoutBadge] of [[1,6],[4,7],[9,8],[11,10]]){
    const read=(day:number)=>cell(day).evaluate(node=>{
      const rect=node.getBoundingClientRect();
      const shift=node.querySelector("[data-matrix-shift-label]")??node.querySelector('[class*="_plainCellValue_"]');
      const shop=node.querySelector("[data-matrix-related-schedules]");
      return [shift,shop].map(label=>{
        if(!label)return null;
        const css=getComputedStyle(label), glyph=label.getBoundingClientRect();
        const text=document.createRange();text.selectNodeContents(label);
        return {
          color:css.color,font:css.font,lineHeight:css.lineHeight,
          whiteSpace:css.whiteSpace,ellipsis:css.textOverflow,text:label.textContent,
          y:Math.round(glyph.top-rect.top),height:Math.round(glyph.height),
          lines:new Set([...text.getClientRects()].map(r=>Math.round(r.top))).size,
        };
      });
    });
    const badge=await read(withBadge), ordinary=await read(withoutBadge);
    expect(badge[0]).not.toBeNull();
    expect(badge).toEqual(ordinary);
    expect(badge[0]?.lines).toBe(1);
    if(badge[1])expect(badge[1].lines).toBe(1);
  }
  for(const day of [12,13,14,15]){
    expect(await cell(day).evaluate(node=>{
      const cell=node.getBoundingClientRect();
      const label=(node.querySelector("[data-matrix-related-schedules]")?.parentElement??
        node.querySelector('[class*="_plainCellValue_"]'))!.getBoundingClientRect();
      return Math.abs((label.left+label.right-cell.left-cell.right)/2);
    })).toBeLessThanOrEqual(1);
  }
  await page.screenshot({path:testInfo.outputPath("GF3-related-shop-labels.png"),animations:"disabled"});

  await cell(1).getByRole("button",{name:"Swap",exact:true}).click();
  await page.getByRole("dialog",{name:"Swap"}).getByRole("button",{name:"Details"}).click();
  await expect(matrix.getByRole("status")).toHaveText("Swap 1");
  await cell(2).getByRole("button",{name:"Review request",exact:true}).click();
  await expect(matrix.getByRole("status")).toHaveText("Pending 12");
  await cell(3).getByRole("button",{name:"Correction approved",exact:true}).click();
  await page.getByRole("dialog",{name:"Correction approved"}).getByRole("button",{name:"Details"}).click();
  await expect(matrix.getByRole("status")).toHaveText("Correction 17");
  await cell(1).getByRole("button",{name:/Also works in: F31/}).click();
  await expect(matrix.getByRole("status")).toHaveText("Related shops 1");
  await expect(cell(4).getByRole("button",{name:"Review request",exact:true})).toHaveCount(0);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true);
});

test("the matrix centers ordinary shifts and shop labels with a subtle single-edge grid",async({page,isMobile},testInfo)=>{
  await page.setViewportSize({width:isMobile?390:1440,height:840});
  await page.goto("/e2e/fixtures/viewport.html?case=matrixRelatedStatus&wide");
  const matrix=page.getByRole("main",{name:"Schedule with related shops"});
  for(const key of ["1:1","1:3","1:5","1:6","1:10","1:11","1:12","1:13"]){
    const target=matrix.locator(`[data-cell-key="${key}"]`);
    await expect(target).toBeVisible();
    const geometry=await target.evaluate(node=>{
      const cell=node.getBoundingClientRect();
      const label=(node.querySelector("[data-matrix-related-schedules]")?.parentElement??
        node.querySelector('[class*="_plainCellValue_"]'))!.getBoundingClientRect();
      const leadingBadge=node.querySelector("[data-matrix-status-control]:last-child")?.getBoundingClientRect();
      const {borderRightWidth,borderRightColor,borderBottomWidth,borderBottomColor,borderLeftWidth,borderTopWidth}=getComputedStyle(node);
      return {
        centered:Math.abs((label.left+label.right-cell.left-cell.right)/2),
        clearsBadge:!leadingBadge||label.left>=leadingBadge.right+2,
        grid:[borderRightWidth,borderRightColor,borderBottomWidth,borderBottomColor,borderLeftWidth,borderTopWidth],
      };
    });
    expect(geometry.centered,key).toBeLessThanOrEqual(1);
    expect(geometry.clearsBadge,key).toBe(true);
    expect(geometry.grid,key).toEqual([
      "1px","rgba(113, 113, 122, 0.08)","1px","rgba(113, 113, 122, 0.08)","0px","0px",
    ]);
  }
  await matrix.screenshot({path:testInfo.outputPath("GF3-centered-cell-grid.png"),animations:"disabled"});
});

test("the manager editor derives both shop labels from other schedules without dropping the pending lock", {tag:"@manager-pc-only"}, async ({page},testInfo)=>{
  await page.setViewportSize({width:1440,height:900});
  await page.emulateMedia({reducedMotion:"reduce"});
  await page.addInitScript(()=>localStorage.setItem("gf3.auth.access-token","synthetic-cross-shop"));
  const home={
    id:3,containerId:1,shopId:3,name:"Main shop",note:"",year:2026,month:12,lockedCells:[{employeeId:7,dayOfMonth:2}],
    publicationStatus:"public",allowSwap:true,peoplePerShift:1,shift1Time:"09:00 - 15:00",shift2Time:"15:00 - 21:00",
    maxHoursPerEmpMonth:160,maxConsecutiveDays:5,maxConsecutiveFull:3,maxFullPerMonth:10,
  };
  const graphs=[home,{...home,id:4,shopId:4,name:"F31",lockedCells:[]},{...home,id:5,shopId:5,name:"F32",lockedCells:[]}];
  const slots=[3,4,5].map(id=>({
    id,scheduleId:id,employeeId:7,dayOfMonth:2,slotNo:1,fromTime:id===3?"09:00":"16:00",toTime:id===3?"15:00":"22:00",status:"ASSIGNED",
  }));
  const correction={
    id:21,containerId:1,scheduleId:3,scheduleSlotId:3,employeeId:7,employeeName:"Ada Worker",status:"pending",isCellLocked:true,
    isDayOffRequest:false,requestType:"adjustShift",scheduleName:home.name,shopName:home.name,year:2026,month:12,
    dayOfMonth:2,originalFromTime:"09:00",originalToTime:"15:00",requestedFromTime:"08:00",requestedToTime:"14:00",
    createdAtUtc:"2026-12-01T10:00:00Z",comment:null,
  };
  await page.route("**/api/**",async route=>{
    const url=new URL(route.request().url()),path=url.pathname;
    let payload:unknown=[];
    if(path==="/api/auth/session")payload={role:"manager",workspaceMode:"pc",managerId:1,userName:"Fixture",displayName:"Manager",isSystemManager:true};
    else if(path==="/api/account-language")payload={language:"en"};
    else if(path==="/api/containers/1")payload={id:1,name:"Retail schedule"};
    else if(path==="/api/containers/1/graphs")payload=graphs;
    else if(path==="/api/containers/1/graphs/3")payload=home;
    else if(path==="/api/containers/1/graphs/3/employees")payload=[{id:1,scheduleId:3,employeeId:7,displayOrder:0}];
    else if(path==="/api/employees")payload=[{id:7,firstName:"Ada",lastName:"Worker"}];
    else if(path==="/api/shops")payload=graphs.map(graph=>({id:graph.shopId,name:graph.name}));
    else if(path.endsWith("/slots"))payload=slots.filter(s=>path.endsWith(`/${s.scheduleId}/slots`));
    else if(path==="/api/containers/1/graphs/3/shift-corrections")payload=[correction];
    else if(path.includes("notepad"))payload={notes:[],state:{isExpanded:false,isPinned:false,height:700}};
    await route.fulfill({json:payload});
  });
  await mockManagerPresence(page,1);
  await page.goto("/container/1/graphs/3/edit");
  const cell=page.locator('[data-cell-key="7:2"]');
  await expect(cell.getByText("F31, F32",{exact:true})).toBeVisible();
  const shift=cell.locator("[data-matrix-shift-label]");
  await expect(shift).toContainText("09:00 - 15:00");
  await expect(cell.locator("[data-matrix-status-control]")).toHaveCount(2);
  expect(await shift.evaluate(node=>node.clientWidth>=node.scrollWidth-1)).toBe(true);
  const ordinary=page.locator('[data-cell-key="7:3"]');
  expect(await ordinary.evaluate(node=>{
    const cell=node.getBoundingClientRect();
    const label=node.querySelector('[class*="_plainCellValue_"]')!.getBoundingClientRect();
    return Math.abs((label.left+label.right-cell.left-cell.right)/2);
  })).toBeLessThanOrEqual(1);
  const target=cell.getByRole("button",{name:/Locked cell Pending correction Ada Worker day 2/});
  await expect(target).toHaveAccessibleName(/F31, F32/);
  await target.press("F2");
  await expect(cell.getByRole("textbox")).toHaveCount(0);
  await expect(cell.getByRole("button",{name:"Review request",exact:true})).toHaveCount(0);
  await cell.screenshot({path:testInfo.outputPath("GF3-manager-cell-related-label.png"),animations:"disabled"});
});
