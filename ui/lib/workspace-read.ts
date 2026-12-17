// A local API restart can briefly make a workspace read unavailable. Only GETs use this retry.
export async function readWorkspace(url:string, current:()=>boolean, read:typeof fetch=fetch,
  wait:()=>Promise<void>=()=>new Promise(resolve=>setTimeout(resolve,700))) {
  const res=await read(url,{cache:"no-store"});
  if (![502,503,504].includes(res.status) || !current()) return res;
  await wait();
  return current() ? read(url,{cache:"no-store"}) : res;
}
