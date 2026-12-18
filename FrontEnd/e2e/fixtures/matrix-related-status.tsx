import { useState } from "react";
import { ContainerGraphMatrix } from "../../src/entities/containers/ui/ContainerGraphMatrix";
import { swap } from "./viewport-data";

const graph={year:2026,month:9};
const columns=[1,2].map(employeeId=>({
  employeeId,kind:"employee" as const,manualColumnId:null,graphEmployeeId:employeeId,label:employeeId===1?"Ada":"Grace",
  minHoursMonth:null,totalMinutes:0,totalText:"",
}));
const values=[1,2,3,4,5,6,7,8,9,10,11,12,13,14].map(day=>[`1:${day}`,day>11?"-":day===8||day===9?"15:00 - 22:0very long note from schedule": "09:00 - 15:00"]);
const cells=Object.fromEntries(values);
const related={"1:1":"F31","1:2":"F31, F32","1:3":"F32","1:4":"F31, F32, East warehouse and service desk",
  "1:6":"F31","1:7":"F31, F32, East warehouse and service desk","1:8":"Test4","1:9":"Test4","1:12":"F31","1:13":"F31"};
const fill={id:1,backgroundColor:"#d1fae5",textColor:"#12714a",backgroundColorArgb:0,textColorArgb:0};
const accepted={...swap,fromTime:"09:00",toTime:"15:00",fromEmployeeName:"Ada",acceptedByEmployeeName:"Grace"};
const approvals=new Map([["1:3",{
  id:17,status:"approved" as const,scheduleId:9,containerId:2,year:2026,month:9,dayOfMonth:3,employeeId:1,employeeName:"Ada",
  scheduleSlotId:1,requestType:"adjustShift" as const,scheduleName:"First graph",shopName:"Main store",isDayOffRequest:false,
  requestedFromTime:"09:00",requestedToTime:"15:00",originalFromTime:"08:00",originalToTime:"14:00",
  activeGraphCellValue:"09:00 - 15:00",comment:null,createdAtUtc:"2026-09-01T10:00:00Z",
}]]);

export function MatrixRelatedStatusFixture(){
  const [action,setAction]=useState("");
  const wide=new URLSearchParams(window.location.search).has("wide");
  return <main aria-label="Schedule with related shops" style={{width:"100%",maxWidth:wide?460:380,minWidth:0}}>
    <ContainerGraphMatrix graph={graph} columns={columns} cellMap={cells} visualHintMap={related} stretchColumns={!wide} maxAutoColumnWidth={wide?205:135}
      swapEventsByCell={new Map([["1:1",[accepted]],["1:4",[{...accepted,id:2,dayOfMonth:4}]],["1:5",[{...accepted,id:3,dayOfMonth:5}]]])}
      swapHighlightColor="#a7f3d0" onSwapDetails={id=>setAction("Swap "+id)}
      onCellChange={()=>setAction("Unexpected edit")} onVisualHintCellClick={(_,day)=>setAction("Related shops "+day)}
      pendingCorrectionIds={new Map([["1:2",12],["1:4",13]])} protectedCorrectionValues={new Map([["1:2","15:00 - 20:00"]])}
      lockedCellKeys={new Set(["1:4","1:9","1:11","1:12","1:14"])} styleMap={{"1:8":fill,"1:9":fill,"1:10":fill,"1:11":fill}} onPendingCorrectionClick={id=>setAction("Pending "+id)}
      approvedCorrectionsByCell={approvals} onCorrectionDetails={id=>setAction("Correction "+id)}
    />
    <output>{action}</output>
  </main>;
}
