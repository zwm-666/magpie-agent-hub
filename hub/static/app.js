"use strict";
const $ = id => document.getElementById(id);
let state = null, selected = null, session = null, job = null, cursor = 0, rows = [], sessionOffset = 0, messageOffset = 0;
let running = false, draft = null, streamText = "", pendingSnapshots = [];
let activeRuntime="local";
async function post(path, body) {
  const r = await fetch(path, {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)});
  const value = await r.json(); if(!r.ok) throw new Error(value.error || value.message || r.statusText); return value;
}
const call = (name, args={}) => post("/api/call", {name, arguments:args});
function notice(text="") { $("notice").textContent = text; }
function button(text, fn, cls="") { const b=document.createElement("button"); b.textContent=text; b.className=cls; b.onclick=()=>Promise.resolve(fn()).catch(e=>notice(e.message)); return b; }
function message(role, text) {
  const box=document.createElement("div"); box.className="message "+role;
  const label=document.createElement("div"); label.className="role"; label.textContent=role==="user"?"你":role==="error"?"运行提示":(selected?.name||"AGENT");
  const body=document.createElement("div"); body.className="body"; body.textContent=text; box.append(label,body); $("messages").append(box); $("messages").scrollTop=$("messages").scrollHeight; return body;
}
function workspaceOptions() {
  const previous=$("workspace").value; $("workspace").replaceChildren();
  const workspaces=state.workspace_by_runtime?.[activeRuntime]||[];
  for(const w of workspaces) { const o=document.createElement("option"); o.value=w; o.textContent=w; $("workspace").append(o); }
  if(workspaces.includes(previous)) $("workspace").value=previous;
  if(!workspaces.length) {const o=document.createElement("option");o.value="";o.textContent="请为此环境授权工作目录";$("workspace").append(o);}
}
function renderAgents() {
  $("agents").replaceChildren();
  for(const a of state.agents.filter(x=>(x.runtime_id||"local")===activeRuntime)) {
    const b=button("",()=>selectAgent(a),"agent"+(selected?.id===a.id?" active":"")+(!a.installed?" unavailable":""));
    const icon=document.createElement("span"); icon.className="letter"; icon.textContent=a.name[0]; const name=document.createElement("span"); name.textContent=a.name;
    const dot=document.createElement("span"); dot.className="dot"; b.append(icon,name,dot); b.title=a.executable||"未检测到 CLI"; $("agents").append(b);
  }
}
async function refresh() { state=await call("agents_list"); $("runtime").replaceChildren(); for(const r of state.runtimes||[{id:"local",label:"本机"}]){const o=document.createElement("option");o.value=r.id;o.textContent=r.label;$("runtime").append(o);} $("runtime").value=activeRuntime; workspaceOptions(); if(selected) selected=state.agents.find(x=>x.id===selected.id); renderAgents(); }
function newConversation() { if(running) return notice("请先等待或停止当前任务"); session=null; messageOffset=0; $("messages").replaceChildren(); $("heading").textContent=(selected?.name||"Agent")+" · 新对话"; $("mode").textContent="新建对话 · 仅启动本机 CLI"; $("more-messages").hidden=true; }
async function selectAgent(a) {
  if(running) return notice("请先等待或停止当前任务"); selected=a; rows=[]; sessionOffset=0; newConversation(); renderAgents(); $("sessions").replaceChildren(); $("permission").replaceChildren(); $("session-count").textContent=""; $("more-sessions").hidden=true; notice(a.problem || (!a.installed?"没有检测到 CLI。可以浏览已授权历史；发送需要先安装或指定原生 CLI。":""));
  const root=state.history_roots[a.id];
  if(root && !a.history_allowed) {
    const panel=document.createElement("div"); panel.className="grant"; panel.textContent="此 Agent 的历史尚未授权。确认后，本面板可读取以下目录内的对话正文：";
    const code=document.createElement("code"); code.textContent=root; panel.append(code,button("授权读取本地历史",async()=>{
      if(!confirm("授权本面板读取 "+root+" 内的对话正文？此操作不会修改 Magpie 的权限。")) return;
      await post("/api/grant",{agent:a.id,allowed:true}); await refresh(); await selectAgent(selected);
    })); $("permission").append(panel);
  } else if(root) {
    $("permission").append(button("撤销本面板的历史读取授权",async()=>{await post("/api/grant",{agent:a.id,allowed:false}); await refresh(); await selectAgent(selected);},"subtle")); await loadSessions();
  } else $("permission").textContent="此 Agent 目前仅支持检测，历史格式尚未适配。";
  $("send").disabled=!a.capabilities.send;
}
async function loadSessions() { const result=await call("sessions_list",{agent:selected.id,offset:sessionOffset,limit:100}); rows.push(...result.items); sessionOffset+=result.items.length; $("more-sessions").hidden=sessionOffset>=result.total; $("session-count").textContent="已加载 "+rows.length+" / "+result.total+" 个会话"; renderSessions(); }
function renderSessions() {
  const filter=$("search").value.toLowerCase(); $("sessions").replaceChildren();
  for(const row of rows.filter(x=>(x.title+" "+x.cwd).toLowerCase().includes(filter))) {
    const b=button("",async()=>{if(running) return notice("请先停止当前任务"); session=row; messageOffset=0; $("messages").replaceChildren(); $("heading").textContent=row.title; $("mode").textContent="续聊 "+row.session_id; renderSessions(); await loadMessages();},"session"+(session?.id===row.id?" active":""));
    const title=document.createElement("strong"); title.textContent=row.title; const date=document.createElement("small"); date.textContent=new Date(row.updated*1000).toLocaleString()+" · "+(row.cwd||selected.name); b.append(title,date); $("sessions").append(b);
  }
}
async function loadMessages() { const r=await call("session_read",{session:session.id,offset:messageOffset,limit:100}); for(const m of r.items) message(m.role,m.text+(m.truncated?"\n[消息过长，已截断]":"")); messageOffset+=r.items.length; $("more-messages").hidden=messageOffset>=r.total; if(r.lineage_complete===false) notice("当前显示 Hermes 单个物理会话的公开消息；跨压缩链的完整历史请在原生 Hermes 中查看。"); }
function busy(value) { running=value; $("send").disabled=value||!selected?.capabilities.send; $("cancel").hidden=!value; $("state").textContent=value?"回复中":"就绪"; }
async function poll() {
  try {
    const r=await call("job_poll",{job_id:job,after:cursor});
    if(cursor && r.truncated_before>cursor+1) notice("事件缓冲区已截断；完整历史请在原生 Agent 中查看。");
    for(const e of r.events) {
      if(e.type==="session") { if(!session) session={id:selected.id+":"+e.session_id,agent:selected.id,session_id:e.session_id,title:"当前对话",owned:true}; $("mode").textContent="续聊 "+e.session_id; }
      if(e.type==="delta") { if(!draft) {draft=message("assistant","");streamText="";} streamText+=e.text; draft.textContent=streamText; }
      if(e.type==="message") {
        if(e.snapshot && draft) { draft.textContent=e.text; draft=null; streamText=""; }
        else message("assistant",e.text);
      }
      if(e.type==="error") message("error",e.text);
    }
    cursor=r.cursor;
    if(["queued","running"].includes(r.status)) setTimeout(poll,450);
    else { busy(false); $("state").textContent=({completed:"已完成",failed:"执行失败",cancelled:"已停止",cancel_unconfirmed:"取消未确认"})[r.status]||r.status; draft=null; }
  } catch(e) {busy(false); notice("读取任务状态失败："+e.message);}
}
$("composer").onsubmit=async e=>{e.preventDefault();try{
  if(running||!selected) return; const text=$("prompt").value; if(!text.trim()) return;
  if(session&&!session.owned&&!selected.history_allowed) {notice("继续现有会话会读取历史。请先授权此 Agent 的历史读取。");return;}
  busy(true); const result=await call("message_send",{agent:selected.id,message:text,workspace:$("workspace").value,session_id:session?.session_id});
  job=result.job_id;cursor=0;draft=null;streamText="";message("user",text);$("prompt").value="";notice();poll();
}catch(error){busy(false);notice(error.message);}};
$("prompt").onkeydown=e=>{if(e.ctrlKey&&e.key==="Enter") $("composer").requestSubmit();};
$("cancel").onclick=()=>call("job_cancel",{job_id:job}).catch(e=>notice(e.message));
$("add-workspace").onclick=async()=>{try{const p=prompt("输入此运行环境内已存在的绝对工作目录。WSL/容器请填 Linux 路径，例如 /workspace；本机 Windows 请填盘符路径。Agent 沿用原生工具权限：");if(!p)return;const r=await post("/api/workspace",{path:p,runtime_id:activeRuntime});await refresh();$("workspace").value=r.workspace;}catch(e){notice(e.message);}};
$("refresh").onclick=()=>refresh().then(()=>selected&&selectAgent(selected)).catch(e=>notice(e.message));
$("new").onclick=newConversation;$("search").oninput=renderSessions;
$("runtime").onchange=async()=>{if(running){$("runtime").value=activeRuntime;return notice("请先等待或停止当前环境的任务");}activeRuntime=$("runtime").value;selected=null;rows=[];session=null;$("sessions").replaceChildren();$("permission").replaceChildren();$("session-count").textContent="";$("more-sessions").hidden=true;workspaceOptions();renderAgents();newConversation();$("send").disabled=true;notice("请选择此运行环境中的 Agent。仅自动发现已运行的 WSL 和 Docker 容器；环境启动后重启面板即可重新探测。");};
$("toggle-history").onclick=()=>document.querySelector(".shell").classList.toggle("show-history");
$("more-sessions").onclick=()=>loadSessions().catch(e=>notice(e.message));$("more-messages").onclick=()=>loadMessages().catch(e=>notice(e.message));
refresh().catch(e=>notice(e.message));
