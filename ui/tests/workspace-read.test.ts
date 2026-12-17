import {test} from "node:test";
import assert from "node:assert/strict";
import {readWorkspace} from "../lib/workspace-read.ts";

test("a cold-start gateway failure retries a current GET only once",async()=>{
  let calls=0;
  const read=async()=>new Response(null,{status:++calls===1?502:200});
  assert.equal((await readWorkspace("/api/engine/flow",()=>true,read,async()=>{})).status,200);
  assert.equal(calls,2);
  calls=0;
  const repeated=async()=>{calls++; return new Response(null,{status:503});};
  assert.equal((await readWorkspace("/api/engine/board",()=>true,repeated,async()=>{})).status,503);
  assert.equal(calls,2);
});
test("a missing record or superseded request makes no further request",async()=>{
  let calls=0;
  let current=true;
  const read=async()=>{calls++;return new Response(null,{status:502});};
  await readWorkspace("/api/engine/board",()=>current,read,async()=>{current=false;});
  assert.equal(calls,1);
  await readWorkspace("/api/engine/flow",()=>true,async()=>{calls++;return new Response(null,{status:404});},async()=>assert.fail());
  assert.equal(calls,2);
});
