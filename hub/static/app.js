"use strict";
const $ = id => document.getElementById(id);
let state = null, selected = null, session = null, job = null, cursor = 0, rows = [], sessionOffset = 0, messageOffset = 0;
let running = false, refreshing = false, draft = null, streamText = "", pendingSnapshots = [], collapsedProjects = new Set();
let activeRuntime="local";
const VISIBILITY_KEY="magpie-agent-visibility";
let visibility={};
function readVisibility() {
  const raw=localStorage.getItem(VISIBILITY_KEY);
  if(!raw) return {};
  try {
    const saved=JSON.parse(raw);
    if(saved && typeof saved==="object" && !Array.isArray(saved)) return saved;
  } catch(e) { /* Ignore malformed preferences and use installation defaults. */ }
  return {};
}
function isAgentVisible(agent) {
  const saved=visibility[agent.id];
  return typeof saved==="boolean"?saved:Boolean(agent.installed);
}
function writeVisibility(agentId, visible) {
  try {
    const saved=readVisibility();
    saved[agentId]=visible;
    localStorage.setItem(VISIBILITY_KEY,JSON.stringify(saved));
    visibility=saved;
    return true;
  } catch(e) { notice("无法保存 Agent 显示设置："+e.message); return false; }
}
async function post(path, body) {
  const r = await fetch(path, {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)});
  const value = await r.json(); if(!r.ok) throw new Error(value.error || value.message || r.statusText); return value;
}
const call = (name, args={}) => post("/api/call", {name, arguments:args});
function notice(text="") { $("notice").textContent = text; }
function button(text, fn, cls="") { const b=document.createElement("button"); b.type="button"; b.textContent=text; b.className=cls; b.onclick=()=>Promise.resolve(fn()).catch(e=>notice(e.message)); return b; }
function renderBody(parent, text) {
  const chunks=String(text??"").replace(/\r\n/g,"\n").split(/(```[^\n]*\n[\s\S]*?```)/g);
  for(const chunk of chunks) {
    const fence=chunk.match(/^```([^\n]*)\n([\s\S]*?)```$/);
    if(fence) { const pre=document.createElement("pre"), code=document.createElement("code"); code.textContent=fence[2]; if(fence[1].trim()) code.dataset.language=fence[1].trim().slice(0,40); pre.append(code); parent.append(pre); continue; }
    for(const part of chunk.split(/\n{2,}/)) { if(!part) continue; const p=document.createElement("p"); part.split("\n").forEach((line,i)=>{if(i)p.append(document.createElement("br"));p.append(document.createTextNode(line));}); parent.append(p); }
  }
}
function message(role, text) {
  const kind=role==="user"?"user":role==="error"?"error":"agent", box=document.createElement("article"); box.className="message "+kind;
  const identity=document.createElement("div"), avatar=document.createElement("span"), label=document.createElement("span"), body=document.createElement("div");
  identity.className="message-identity"; avatar.className="avatar"; label.className="role"; body.className="body";
  avatar.setAttribute("aria-hidden","true");
  avatar.textContent=kind==="user"?"你":kind==="error"?"!":(selected?.name||"A").slice(0,1);
  label.textContent=kind==="user"?"你":kind==="error"?"运行提示":(selected?.name||"Agent");
  identity.append(avatar,label); renderBody(body,text); box.append(identity,body); $("messages").append(box); $("messages").scrollTop=$("messages").scrollHeight; return body;
}
function modelInfo(agent=selected) { return state?.models_by_agent?.[agent?.id]||{items:[],source:""}; }
function renderModels(previous="") {
  const select=$("model"), info=modelInfo();
  select.replaceChildren(new Option("沿用原生配置",""));
  for(const item of info.items||[]) {
    if(item?.id) select.append(new Option(item.name||item.id,item.id));
  }
  select.value=(info.items||[]).some(item=>item?.id===previous)?previous:"";
  select.title=select.options.length>1 && info.source?"模型列表来自原生元数据："+info.source:"沿用原生配置";
}
function sendProblem() { if(refreshing)return "正在刷新状态，请稍候"; if(running)return "当前任务正在运行，请先停止或等待完成"; if(!selected)return "请先选择一个 Agent"; if(!selected.capabilities?.send)return selected.problem||"发送不可用：后端尚未核实此 Agent 的 CLI 发送参数"; if(!$("workspace").value)return "请先授权一个工作目录"; return ""; }
function renderSendState() { const reason=sendProblem(); $("send").disabled=Boolean(reason); $("send-reason").textContent=reason; $("send-reason").hidden=!reason; $("send").title=reason||"发送消息"; }
function workspaceOptions() {
  const previous=$("workspace").value; $("workspace").replaceChildren();
  const workspaces=state.workspace_by_runtime?.[activeRuntime]||[];
  for(const w of workspaces) { const o=document.createElement("option"); o.value=w; o.textContent=w; $("workspace").append(o); }
  if(workspaces.includes(previous)) $("workspace").value=previous;
  if(!workspaces.length) {const o=document.createElement("option");o.value="";o.textContent="请为此环境授权工作目录";$("workspace").append(o);}
}
function renderAgents() {
  $("agents").replaceChildren();
  for(const a of state.agents.filter(x=>(x.runtime_id||"local")===activeRuntime&&isAgentVisible(x))) {
    const b=button("",()=>selectAgent(a),"agent"+(selected?.id===a.id?" active":"")+(!a.installed?" unavailable":""));
    const icon=document.createElement("span"); icon.className="letter"; icon.textContent=a.name[0]; const name=document.createElement("span"); name.textContent=a.name;
    const dot=document.createElement("span"); dot.className="dot"; b.append(icon,name,dot); b.title=a.executable||"未检测到 CLI"; $("agents").append(b);
  }
}
function renderAgentVisibility(){
  const box=$("agent-visibility"); if(!box)return; box.replaceChildren();
  (state?.agents||[]).filter(a=>(a.runtime_id||"local")===activeRuntime).forEach(a=>{
    const label=document.createElement("label"), input=document.createElement("input"), text=document.createElement("span");
    input.type="checkbox"; input.checked=isAgentVisible(a); input.dataset.agentId=a.id; text.textContent=(a.name||a.id)+(a.installed?"":"（未安装）"); label.title=a.id; label.append(input,text);
    input.onchange=()=>{
      if(!input.checked&&selected?.id===a.id&&running){input.checked=true;return notice("此 Agent 正在运行，完成或停止任务后才能隐藏");}
      if(!writeVisibility(a.id,input.checked)) { input.checked=isAgentVisible(a); return; }
      if(!input.checked && selected?.id===a.id) clearSelection();
      renderAgents();
    }; box.append(label);
  });
}
function resetSessions() {
  rows=[]; sessionOffset=0; collapsedProjects.clear();
  $("search").value="";
  $("project-filter").replaceChildren(new Option("全部项目",""));
  $("permission").replaceChildren();
  $("session-count").textContent="";
  $("more-sessions").hidden=true;
  newConversation();
}
function clearSelection() {
  selected=null;
  resetSessions();
  renderModels();
  renderSendState();
}
async function fetchStatus(next) {
  const previous=state;
  if(!next?.agents) {
    next=await call("agents_list");
    if(state!==previous) return;
  }
  state=next;
  try { visibility=readVisibility(); }
  catch(e) { notice("无法读取 Agent 显示设置："+e.message); }
  const runtimes=state.runtimes||[{id:"local",label:"本机"}];
  if(!runtimes.some(r=>r.id===activeRuntime)) {
    activeRuntime=runtimes[0]?.id||"local";
    clearSelection();
  }
  $("runtime").replaceChildren(...runtimes.map(r=>new Option(r.label,r.id)));
  $("runtime").value=activeRuntime;
  workspaceOptions();
  if(selected && !running) {
    const id=selected.id;
    const current=state.agents.find(a=>a.id===id && (a.runtime_id||"local")===activeRuntime);
    if(!current || !isAgentVisible(current)) clearSelection();
    else if(current.history_allowed!==selected.history_allowed || previous.history_roots[id]!==state.history_roots[id]) {
      renderAgentVisibility();
      return selectAgent(current);
    } else selected=current;
  }
  renderAgents();
  renderAgentVisibility();
  renderModels($("model").value);
  renderSendState();
}
async function refresh() {
  if(refreshing) return;
  if(running) return notice("请先等待或停止当前任务");
  refreshing=true;
  $("refresh").disabled=true;
  $("refresh").textContent="刷新中…";
  renderSendState();
  try {
    const id=selected?.id;
    await fetchStatus(await post("/api/refresh",{}));
    notice(id && !selected?"原目标已不可用或已隐藏，请重新选择 Agent":"状态已重新探测");
  } catch(e) { notice("刷新失败："+e.message); }
  finally {
    refreshing=false;
    $("refresh").disabled=false;
    $("refresh").textContent="刷新状态";
    renderSendState();
  }
}
function newConversation() {
  if(running) return notice("请先等待或停止当前任务");
  session=null; messageOffset=0;
  $("messages").replaceChildren();
  $("heading").textContent=selected?selected.name+" · 新对话":"选择一个 Agent";
  $("mode").textContent="新建对话 · "+(state?.runtimes?.find(r=>r.id===activeRuntime)?.label||activeRuntime);
  $("state").textContent="就绪";
  $("more-messages").hidden=true;
  renderSessions();
}
async function selectAgent(a) {
  if(running) return notice("请先等待或停止当前任务");
  const model=selected?.id===a.id?$("model").value:"";
  selected=a;
  resetSessions();
  renderAgents();
  renderModels(model);
  renderSendState();
  notice(a.problem || (!a.installed?"没有检测到 CLI。可以浏览已授权历史；发送需要先安装或指定原生 CLI。":""));
  const root=state.history_roots[a.id], metadata=state.history_metadata_paths?.[a.id]||[];
  if(root && !a.history_allowed) {
    const panel=document.createElement("div"); panel.className="grant"; panel.append(document.createTextNode("此 Agent 的历史尚未授权。确认后，本面板可读取以下目录内的对话正文，以及所列原生标题元数据文件中的公开名称："));
    const code=document.createElement("code"); code.textContent=root; panel.append(code);
    for(const path of (Array.isArray(metadata)?metadata:[metadata])) { const meta=document.createElement("code"); meta.textContent=path; panel.append(meta); }
    panel.append(button("授权读取本地历史与公开标题",async()=>{
      if(!confirm("授权本面板读取 "+root+" 及所列标题元数据文件中的公开名称？此操作不会修改 Magpie 的权限。")) return;
      await fetchStatus(await post("/api/grant",{agent:a.id,allowed:true}));
    })); $("permission").append(panel);
  } else if(root) {
    $("permission").append(button("撤销本面板的历史读取授权",async()=>{await fetchStatus(await post("/api/grant",{agent:a.id,allowed:false}));},"subtle")); await loadSessions();
  } else $("permission").textContent="此 Agent 目前仅支持检测，历史格式尚未适配。";
}
async function loadSessions() {
  if(!selected?.history_allowed) return;
  const target=rows, offset=sessionOffset;
  const result=await call("sessions_list",{agent:selected.id,offset,limit:100});
  if(target!==rows || offset!==sessionOffset) return;
  rows.push(...result.items);
  sessionOffset+=result.items.length;
  $("more-sessions").hidden=sessionOffset>=result.total;
  $("session-count").textContent="已加载 "+rows.length+" / "+result.total+" 个会话";
  renderProjectFilter();
  renderSessions();
}
function projectOf(row) { return String(row.cwd||row.project||"未指定项目"); }
function projectLabel(value) { const clean=value.replace(/[\\\/]$/,""); const parts=clean.split(/[\\\/]/); return parts[parts.length-1]||value; }
function sessionTitle(row) { return String(row.title??"").trim()||row.session_id||row.id; }
function renderProjectFilter() {
  const select=$("project-filter"), old=select.value;
  const projects=[...new Set(rows.map(projectOf))].sort();
  select.replaceChildren(new Option("全部项目",""));
  for(const path of projects) select.append(new Option(path,path));
  if(projects.includes(old)) select.value=old;
}
async function openSession(row) {
  if(running) return notice("请先停止当前任务");
  session={...row}; messageOffset=0;
  $("messages").replaceChildren();
  $("more-messages").hidden=true;
  $("heading").textContent=sessionTitle(row);
  $("mode").textContent="续聊 "+row.session_id;
  showHistory(false);
  renderSessions();
  await loadMessages();
}
function renderSessions() {
  const filter=$("search").value.toLowerCase(), project=$("project-filter").value;
  $("sessions").replaceChildren();
  const groups=new Map();
  for(const row of rows) {
    const key=projectOf(row);
    if(project && key!==project) continue;
    if(filter && ![sessionTitle(row),row.session_id,key].join(" ").toLowerCase().includes(filter)) continue;
    if(!groups.has(key)) groups.set(key,[]);
    groups.get(key).push(row);
  }
  for(const [key,items] of groups) {
    const group=document.createElement("details");
    group.className="project-group";
    group.open=!collapsedProjects.has(key);
    group.ontoggle=()=>{
      if(!group.isConnected) return;
      if(group.open) collapsedProjects.delete(key);
      else collapsedProjects.add(key);
    };
    const summary=document.createElement("summary"), heading=document.createElement("strong"), count=document.createElement("small");
    heading.textContent=projectLabel(key);
    summary.title=key;
    count.textContent=items.length+" 个会话";
    summary.append(heading,count);
    if(heading.textContent!==key) {
      const path=document.createElement("small");
      path.className="project-path";
      path.textContent=key;
      summary.append(path);
    }
    group.append(summary);
    for(const row of items) {
      const b=button("",()=>openSession(row),"session"+(session?.id===row.id?" active":""));
      const t=document.createElement("strong"), d=document.createElement("small");
      b.title=t.textContent=sessionTitle(row);
      d.textContent=new Date(row.updated*1000).toLocaleString();
      b.append(t,d);
      group.append(b);
    }
    $("sessions").append(group);
  }
}
async function loadMessages() {
  if(!session) return;
  const current=session, offset=messageOffset;
  const r=await call("session_read",{session:current.id,offset,limit:100});
  if(current!==session || offset!==messageOffset) return;
  for(const m of r.items) message(m.role,m.text+(m.truncated?"\n[消息过长，已截断]":""));
  messageOffset+=r.items.length;
  $("more-messages").hidden=messageOffset>=r.total;
  if(r.lineage_complete===false) notice("当前显示 Hermes 单个物理会话的公开消息；跨压缩链的完整历史请在原生 Hermes 中查看。");
}
function busy(value) { running=value; $("cancel").hidden=!value; $("state").textContent=value?"回复中":"就绪"; renderSendState(); }
async function poll() {
  try {
    const r=await call("job_poll",{job_id:job,after:cursor});
    if(cursor && r.truncated_before>cursor+1) notice("事件缓冲区已截断；完整历史请在原生 Agent 中查看。");
    for(const e of r.events) {
      if(e.type==="session") { if(!session) session={id:selected.id+":"+e.session_id,agent:selected.id,session_id:e.session_id,title:e.session_id,owned:true}; $("mode").textContent="续聊 "+e.session_id; }
      if(e.type==="delta") { if(!draft) {draft=message("assistant","");streamText="";} streamText+=e.text; draft.replaceChildren(); renderBody(draft,streamText); }
      if(e.type==="message") {
        if(e.snapshot && draft) { draft.replaceChildren(); renderBody(draft,e.text); draft=null; streamText=""; }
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
  const problem=sendProblem(); if(problem){notice(problem);renderSendState();return;} const text=$("prompt").value; if(!text.trim()) return;
  if(session&&!session.owned&&!selected.history_allowed) {notice("继续现有会话会读取历史。请先授权此 Agent 的历史读取。");return;}
  busy(true); const args={agent:selected.id,message:text,workspace:$("workspace").value,session_id:session?.session_id}; const model=$("model").value; if(model) args.model=model; const result=await call("message_send",args);
  job=result.job_id;cursor=0;draft=null;streamText="";message("user",text);$("prompt").value="";notice();poll();
}catch(error){busy(false);notice(error.message);}};
$("prompt").onkeydown=e=>{if(e.ctrlKey&&e.key==="Enter") $("composer").requestSubmit();};
$("cancel").onclick=()=>call("job_cancel",{job_id:job}).catch(e=>notice(e.message));
$("add-workspace").onclick=async()=>{
  try {
    const p=prompt("输入此运行环境内已存在的绝对工作目录。WSL/容器请填 Linux 路径，例如 /workspace；本机 Windows 请填盘符路径。Agent 沿用原生工具权限：");
    if(!p) return;
    const runtime=activeRuntime;
    const r=await post("/api/workspace",{path:p,runtime_id:runtime});
    await refresh();
    if(runtime===activeRuntime && state.workspace_by_runtime?.[runtime]?.includes(r.workspace)) {
      $("workspace").value=r.workspace;
      renderSendState();
    }
  } catch(e) { notice(e.message); }
};
$("refresh").onclick=refresh;
$("new").onclick=()=>{ newConversation(); showHistory(false); };
$("search").oninput=renderSessions;
$("project-filter").onchange=renderSessions;
$("runtime").onchange=()=>{
  if(running) { $("runtime").value=activeRuntime; return notice("请先等待或停止当前环境的任务"); }
  activeRuntime=$("runtime").value;
  workspaceOptions();
  clearSelection();
  renderAgents();
  renderAgentVisibility();
  notice("请选择此运行环境中的 Agent。环境启动后可点击刷新状态重新探测。");
};
const shell=document.querySelector(".shell");
function showHistory(show) {
  shell.classList.toggle("show-history",show);
  $("toggle-history").setAttribute("aria-expanded",String(show));
}
$("toggle-history").onclick=()=>showHistory(!shell.classList.contains("show-history"));
function setSidebarCollapsed(collapsed, save=true) {
  shell.classList.toggle("sidebar-collapsed",collapsed);
  if(collapsed) showHistory(false);
  const control=$("collapse-sidebar");
  control.title=collapsed?"展开侧栏":"收起侧栏";
  control.setAttribute("aria-label",control.title);
  control.setAttribute("aria-expanded",String(!collapsed));
  control.textContent=collapsed?"› 展开":"‹ 收起";
  if(!save) return;
  try {
    if(collapsed) localStorage.setItem("magpie-sidebar-collapsed","1");
    else localStorage.removeItem("magpie-sidebar-collapsed");
  } catch(e) { notice("无法保存侧栏设置："+e.message); }
}
$("collapse-sidebar").onclick=()=>setSidebarCollapsed(!shell.classList.contains("sidebar-collapsed"));
$("expand-sidebar").onclick=()=>setSidebarCollapsed(false);
$("agent-settings-toggle").onclick=()=>{
  const panel=$("agent-settings");
  panel.hidden=!panel.hidden;
  $("agent-settings-toggle").setAttribute("aria-expanded",String(!panel.hidden));
};

function applyTheme(name) {
  const theme=$("theme");
  theme.value=name||"system";
  if(!theme.value) theme.value="system";
  document.documentElement.dataset.theme=theme.value;
}
$("theme").onchange=e=>{
  try {
    localStorage.setItem("magpie-theme",e.target.value);
    applyTheme(e.target.value);
  } catch(error) {
    applyTheme(document.documentElement.dataset.theme);
    notice("无法保存主题设置："+error.message);
  }
};

const backgroundKey="magpie-background", maxImageBytes=4*1024*1024;
let backgroundRequest=0;
function readImage(file) {
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>resolve(reader.result);
    reader.onerror=reader.onabort=()=>reject(new Error("读取失败"));
    reader.readAsDataURL(file);
  });
}
async function loadBackground(file) {
  // A later selection or clear must win even if an earlier decode finishes last.
  const request=++backgroundRequest, status=$("background-status");
  if(file && (!/^image\/(png|jpeg|webp|gif)$/i.test(file.type)||!file.size||file.size>maxImageBytes)) {
    status.textContent="请选择 4 MB 以内的 PNG、JPEG、WebP 或 GIF 图片";
    return;
  }
  let value;
  try {
    value=file?await readImage(file):localStorage.getItem(backgroundKey);
    if(request!==backgroundRequest || value===null && !file) return;
    if(typeof value!=="string" || value.length>4*Math.ceil(maxImageBytes/3)+32 ||
       !/^data:image\/(png|jpeg|webp|gif);base64,[a-z0-9+/]+={0,2}$/i.test(value)) {
      throw new Error("无效图片");
    }
    const image=new Image();
    image.src=value;
    await image.decode();
  } catch(e) {
    if(request===backgroundRequest) status.textContent=file?"无法读取本地背景，请重新选择图片":"无法恢复本地背景，请清除或重新选择图片";
    return;
  }
  if(request!==backgroundRequest) return;
  if(file) {
    try { localStorage.setItem(backgroundKey,value); }
    catch(e) {
      status.textContent=e.name==="QuotaExceededError"?"存储空间不足，请选择更小的图片":"无法保存背景，请检查浏览器存储权限后重试";
      return;
    }
  }
  document.documentElement.style.setProperty("--user-background",'url("'+value+'")');
  status.textContent="已使用本地背景";
}
$("background-file").onchange=e=>{
  const file=e.target.files?.[0];
  e.target.value="";
  if(file) return loadBackground(file);
};
$("clear-background").onclick=()=>{
  backgroundRequest++;
  try { localStorage.removeItem(backgroundKey); }
  catch(e) { $("background-status").textContent="无法清除背景，请检查浏览器存储权限后重试"; return; }
  document.documentElement.style.removeProperty("--user-background");
  $("background-status").textContent="背景仅保存在此浏览器";
};
function loadAppearance() {
  try { applyTheme(localStorage.getItem("magpie-theme")); }
  catch(e) { applyTheme("system"); notice("无法恢复主题设置："+e.message); }
  try { setSidebarCollapsed(localStorage.getItem("magpie-sidebar-collapsed")==="1",false); }
  catch(e) { notice("无法恢复侧栏设置："+e.message); }
  loadBackground();
}
$("more-sessions").onclick=()=>loadSessions().catch(e=>notice(e.message));$("more-messages").onclick=()=>loadMessages().catch(e=>notice(e.message));
loadAppearance();fetchStatus().catch(e=>notice(e.message));
