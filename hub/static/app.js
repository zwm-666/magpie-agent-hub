"use strict";
const $ = id => document.getElementById(id);
let state = null, selected = null, session = null, job = null, cursor = 0, rows = [], sessionOffset = 0, messageOffset = 0;
let running = false, refreshing = false, draft = null, streamText = "", submission = null;
const collapsedProjects=new Set();
let metadataEdit=null, nativeProjects=new Map(), nativeSessions=new Map();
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
const writerMessage="该会话已被原生客户端占用；在原入口结束该会话后重试，或选择其他会话";
function writerConflict(value) {
  return [value?.code,value?.error_code,value?.error?.code,value?.error,value?.message,value?.text]
    .some(v=>v===writerMessage || typeof v==="string" && /active_writer_conflict|thread-store conflict|already has an active writer/i.test(v));
}
function errorText(value) {
  if(writerConflict(value)) return writerMessage;
  return value?.error?.message || value?.message || value?.text ||
    (typeof value?.error==="string"?value.error:"") || value?.code || "";
}
async function post(path, body) {
  const r = await fetch(path, {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)});
  const value=await r.json();
  if(!r.ok) throw new Error(errorText(value)||r.statusText);
  return value;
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
  $("messages").querySelector(".welcome")?.remove();
  const kind=role==="user"?"user":role==="error"?"error":"agent", box=document.createElement("article"); box.className="message "+kind;
  const identity=document.createElement("div"), avatar=document.createElement("span"), label=document.createElement("span"), body=document.createElement("div");
  identity.className="message-identity"; avatar.className="avatar"; label.className="role"; body.className="body";
  avatar.setAttribute("aria-hidden","true");
  avatar.textContent=kind==="user"?"你":kind==="error"?"!":(selected?.name||"A").slice(0,1);
  label.textContent=kind==="user"?"你":kind==="error"?"运行提示":(selected?.name||"Agent");
  identity.append(avatar,label); renderBody(body,text); box.append(identity,body); $("messages").append(box); $("messages").scrollTop=$("messages").scrollHeight; return body;
}
function modelInfo(agent=selected) { return state?.models_by_agent?.[agent?.id]||{items:[],source:""}; }
const effortLabels={none:"无",minimal:"最低",low:"低",medium:"中",high:"高",xhigh:"超高",max:"最大"};
function options() { return selected?.options?.[session?"resume":"send"]; }
function sessionModel() {
  return session ? nativeSessions.get(session.session_id)?.model || session.model : modelInfo().current;
}
function renderEffort(previous="") {
  const model=$("model").value || sessionModel();
  const item=modelInfo().items?.find(i=>i.id===model), picker=$("effort");
  const current=session && model===sessionModel() ? nativeSessions.get(session.session_id)?.effort || session.effort : null;
  picker.replaceChildren(new Option(effortLabels[current]||"推理", ""));
  for(const level of item?.efforts || []) picker.append(new Option(effortLabels[level] || level,level));
  picker.value=item?.efforts?.includes(previous)?previous:"";
  picker.hidden=!item?.efforts?.length || !options()?.includes("--effort") || $("model").disabled;
  picker.title="推理强度 · "+(effortLabels[picker.value]||"沿用原生设置");
}
function renderModels(previous="") {
  const select=$("model"), info=modelInfo();
  const items=Array.isArray(info.items)?info.items.filter(item=>item?.id):[];
  const id=sessionModel(), current=items.find(item=>item.id===id)?.name || id;
  select.replaceChildren(new Option(current || "沿用原生配置",""));
  select.options[0].title="沿用原生配置";
  const menu=document.createElement("optgroup"); menu.label="选择模型";
  for(const item of items) menu.append(new Option(item.name||item.id,item.id));
  select.append(menu);
  select.disabled=!items.length || Boolean(options() && !options().includes("--model"));
  select.value=!select.disabled && items.some(item=>item.id===previous)?previous:"";
  renderEffort();
  updatePickerTitles();
}
function updatePickerTitles() {
  const model=$("model");
  model.title=model.selectedOptions[0]?.textContent||"沿用原生配置";
  $("workspace").title=$("workspace").value||"请先授权工作目录";
}
$("model").onchange=()=>{renderEffort();updatePickerTitles();};
$("effort").onchange=()=>renderEffort($("effort").value);
$("workspace").onchange=()=>{
  const option=$("workspace").selectedOptions[0];
  if(option?.dataset.path) {
    $("workspace").value="";
    $("add-workspace").onclick(option.dataset.path);
  }
  updatePickerTitles(); renderSendState();
};
function sendProblem() { if(refreshing)return "正在刷新状态，请稍候"; if(running)return "当前任务正在运行，请先停止或等待完成"; if(!selected)return "请先选择一个 Agent"; if(!selected.capabilities?.send)return selected.problem||"发送不可用：后端尚未核实此 Agent 的 CLI 发送参数"; if(session && selected.capabilities.resume===false)return "此版本不支持续聊"; if(!$("workspace").value)return "请先授权一个工作目录"; return ""; }
function renderSendState() { const reason=sendProblem(); $("send").disabled=Boolean(reason); $("send-reason").textContent=reason; $("send-reason").hidden=!reason; $("send").title=reason||"发送消息"; }
function workspaceOptions() {
  const select=$("workspace"), previous=select.value;
  const paths=state.workspace_by_runtime?.[activeRuntime]||[];
  select.replaceChildren();
  for(const path of paths) {
    const label=projectName(path);
    const option=new Option(label,path); option.title=path; select.append(option);
  }
  if(paths.includes(previous)) select.value=previous;
  else if(session && paths.length) {
    if(paths.includes(session.cwd)) select.value=session.cwd;
    else {select.prepend(new Option("请选择工作目录",""));select.value="";}
  }
  if(!paths.length) select.append(new Option("请先授权目录",""));
  const other=document.createElement("optgroup"); other.label="原生项目 · 选择后确认授权";
  const offered=new Set(paths);
  for(const [path,item] of nativeProjects) {
    for(const root of item.roots||[path]) {
      if(offered.has(root)) continue;
      const option=new Option(projectName(path)+" · "+root,"");
      option.dataset.path=root; other.append(option); offered.add(root);
    }
  }
  if(other.children.length) select.append(other);
  updatePickerTitles();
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
  readNativeMetadata();
  workspaceOptions();
  $("search").value="";
  $("project-filter").value="";
  renderProjectFilter();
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
    const response=await fetch("/api/status",{cache:"no-store"});
    next=await response.json();
    if(!response.ok || !Array.isArray(next?.agents)) throw new Error(errorText(next)||"读取面板状态失败");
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
  if(selected && !running) {
    const id=selected.id;
    const current=state.agents.find(a=>a.id===id && (a.runtime_id||"local")===activeRuntime);
    if(!current || !isAgentVisible(current)) clearSelection();
    else if(current.history_allowed!==selected.history_allowed || previous.history_roots[id]!==state.history_roots[id]) {
      renderAgentVisibility();
      return selectAgent(current);
    } else selected=current;
  }
  readNativeMetadata();
  workspaceOptions();
  renderProjectFilter();
  renderSessions();
  if(session) $("heading").textContent=sessionTitle(session);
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
    if(selected?.history_allowed && selected.id===id) {
      const target=rows;
      const result=await call("sessions_list",{agent:id,offset:0,limit:200});
      if(target===rows) {
        rows=result.items; sessionOffset=rows.length;
        $("more-sessions").hidden=rows.length>=result.total;
        $("session-count").textContent="已加载 "+rows.length+" / "+result.total+" 个会话";
        if(session) {
          const current=rows.find(row=>row.id===session.id);
          if(current) Object.assign(session,current);
          $("heading").textContent=sessionTitle(session);
        }
        renderModels($("model").value); renderProjectFilter(); renderSessions();
      }
    }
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
  resetDraft(); renderModels();
  notice();
  $("messages").replaceChildren($("welcome").content.cloneNode(true));
  $("messages").querySelector("h2").textContent=selected?"和 "+selected.name+" 开始对话":"选择一个 Agent";
  $("heading").textContent=selected?selected.name+" · 新对话":"选择一个 Agent";
  $("mode").textContent="新建对话 · "+(state?.runtimes?.find(r=>r.id===activeRuntime)?.label||activeRuntime);
  $("state").textContent="就绪";
  $("more-messages").hidden=true;
  renderSessions(); renderSendState();
}
async function selectAgent(a) {
  if(running) return notice("请先等待或停止当前任务");

  selected=a;
  resetSessions();
  renderAgents();
  renderModels();
  renderSendState();
  notice(a.problem || (!a.installed?"没有检测到 CLI。可以浏览已授权历史；发送需要先安装或指定原生 CLI。":""));
  const root=state.history_roots[a.id], metadata=state.history_metadata_paths?.[a.id]||[];
  if(root && !a.history_allowed) {
    const panel=document.createElement("div"); panel.className="grant"; panel.append(document.createTextNode("此 Agent 的历史尚未授权。确认后，本面板可读取以下目录内的对话正文，以及原生标题、模型和本机 Codex 桌面项目分组（含路径与置顶）："));
    const code=document.createElement("code"); code.textContent=root; panel.append(code);
    for(const path of (Array.isArray(metadata)?metadata:[metadata])) { const meta=document.createElement("code"); meta.textContent=path; panel.append(meta); }
    panel.append(button("授权读取本地历史与公开标题",async()=>{
      if(!confirm("授权本面板读取 "+root+" 及原生标题、模型和项目分组信息？此操作不会修改 Magpie 的权限。")) return;
      await fetchStatus(await post("/api/grant",{agent:a.id,allowed:true}));
    })); $("permission").append(panel);
  } else if(root) {
    $("permission").append(button("撤销本面板的历史读取授权",async()=>{if(running) return notice("请先停止当前任务"); await fetchStatus(await post("/api/grant",{agent:a.id,allowed:false}));},"subtle")); await loadSessions();
  } else $("permission").textContent="此 Agent 目前仅支持检测，历史格式尚未适配。";
}
async function loadSessions() {
  if(!selected?.history_allowed) return;
  const target=rows, offset=sessionOffset;
  const result=await call("sessions_list",{agent:selected.id,offset,limit:200});
  if(target!==rows || offset!==sessionOffset) return;
  rows.push(...result.items);
  sessionOffset+=result.items.length;
  $("more-sessions").hidden=sessionOffset>=result.total;
  $("session-count").textContent="已加载 "+rows.length+" / "+result.total+" 个会话";
  renderProjectFilter();
  renderSessions();
}
// Native metadata is scoped to a complete target ID. Collections can be lists
// or maps keyed by a fixed project path or the native session_id.
function metadataIndex(collection,field) {
  const index=new Map();
  if(Array.isArray(collection)) {
    for(const item of collection) {
      const id=item?.[field]||item?.id;
      if(typeof id==="string" && id) index.set(id,item);
    }
  } else {
    for(const [id,item] of Object.entries(collection||{})) {
      index.set(id,typeof item==="string"?{name:item}:item);
    }
  }
  return index;
}
let desktop={}, projectIds=new Map(), rootProjects=new Map();
function readNativeMetadata() {
  const meta=state?.native_metadata_by_agent?.[selected?.id];
  const registered=metadataIndex(meta?.projects,"path");
  nativeSessions=metadataIndex(meta?.sessions,"session_id");
  desktop=selected?.id==="codex" && selected.history_allowed ? state.desktop_sidebar||{} : {};
  projectIds=new Map(); rootProjects=new Map(); nativeProjects=new Map();
  const legacy=metadataIndex(desktop.projects,"path");
  const catalog=meta?.catalog?.length ? meta.catalog : desktop.projects||[];
  for(const project of catalog) {
    const item=registered.get(project.path), saved=legacy.get(project.path);
    if(project.project_id) projectIds.set(project.project_id,project.path);
    nativeProjects.set(project.path,{...saved,...project,...item,name:item?.name||project.name||saved?.name,
      can_rename:project.roots.length===1 && item?.can_rename===true});
    for(const root of project.roots) rootProjects.set(root,project.path);
  }
  for(const [path,item] of registered) {
    const group=rootProjects.get(path)||path;
    if(item.project_id) projectIds.set(item.project_id,group);
    if(!nativeProjects.has(group) && (item.project_id || item.name || item.can_rename)) nativeProjects.set(group,item);
  }
}
function projectOf(row) {
  const id=row.session_id, meta=nativeSessions.get(id);
  if(projectIds.has(meta?.project_id)) return projectIds.get(meta.project_id);
  if(Object.hasOwn(desktop.membership||{},id)) return desktop.membership[id] || "未分组";
  if(rootProjects.has(meta?.path)) return rootProjects.get(meta.path);
  if(state.native_metadata_by_agent?.[selected?.id]?.catalog?.length) return rootProjects.get(row.cwd)||"未分组";
  return rootProjects.get(row.cwd) || String(row.cwd||row.project||"未分组");
}
function projectLabel(path) {
  const parts=path.replace(/[\\/]$/,"").split(/[\\/]/);
  return parts[parts.length-1]||path;
}
function nativeName(item) {
  return String(item?.name||item?.display_name||item?.title||"").trim();
}
function projectName(path) { return nativeName(nativeProjects.get(path))||projectLabel(path); }
function sessionTitle(row) { return nativeName(nativeSessions.get(row.session_id))||String(row.title??"").trim()||row.session_id||row.id; }
function allProjects() { return new Set([...nativeProjects.keys(),...rows.map(projectOf)]); }
function renderProjectFilter() {
  const select=$("project-filter"), old=select.value, projects=allProjects();
  select.replaceChildren(new Option("全部项目",""));
  for(const path of projects) {
    const name=nativeName(nativeProjects.get(path));
    select.append(new Option(name && name!==path?name+" · "+path:path,path));
  }
  if(projects.has(old)) select.value=old;
}

// Only an explicit per-item permission enables a native write.
function canEdit(item,action) {
  return (item?.["can_"+action]??item?.capabilities?.[action])===true;
}
function itemActions(kind,id,label,item) {
  const rename=Boolean(id) && canEdit(item,"rename"), pin=Boolean(id) && canEdit(item,"pin");
  const action=button(rename||pin?"⋯":"ⓘ",()=>{
    if(running||refreshing) return notice("请等待当前任务或刷新完成");
    const project=kind==="project", type=project?"项目":"会话";
    metadataEdit={agent:selected.id,kind,id,item,label,rows};
    $("metadata-title").textContent=type+" · "+label;
    $("metadata-id").textContent=id;
    $("rename-field").hidden=$("metadata-name").disabled=$("metadata-save").hidden=!rename;
    $("metadata-name").value=label;
    $("metadata-pin").hidden=!pin;
    $("metadata-pin").textContent=item.pinned?"取消置顶":"置顶";
    const meta=state.native_metadata_by_agent?.[selected.id];
    const reason=item.reason||meta?.[kind+"_reason"]||meta?.reason;
    const help=[];
    if(project && rename) help.push("只修改原生项目显示名，不移动目录。");
    if(!rename) help.push(item.rename_reason||(project && item.roots?.length===1?"请先在输入栏选择并授权此项目目录。":"当前 Agent 未提供此"+type+"的原生重命名接口。"));
    if(!pin) help.push(item.pin_reason||"当前 Agent 未提供此"+type+"的原生置顶接口。");
    if(reason && (!rename||!pin)) help.push(reason);
    $("metadata-help").textContent=help.join(" ");
    $("metadata-result").textContent="";
    $("metadata-dialog").showModal();
    if(rename) $("metadata-name").select();
  },"item-actions");
  action.title=rename||pin?"管理名称与置顶":"查看原生支持情况";
  action.setAttribute("aria-label",label+" · "+action.title);
  action.setAttribute("aria-haspopup","dialog");
  return action;
}
async function saveMetadata(action) {
  const edit=metadataEdit;
  if(!edit?.id || edit.pending || !canEdit(edit.item,action)) return;
  const {agent,kind,id,item}=edit, renaming=action==="rename";
  if(selected?.id!==agent || edit.rows!==rows || running || refreshing) {
    $("metadata-result").textContent="当前目标或状态已改变，请关闭后重新选择。";
    return;
  }
  const change=renaming?{name:$("metadata-name").value.trim()}:{pinned:item.pinned!==true};
  if(renaming && (!change.name || change.name===edit.label)) {
    $("metadata-result").textContent="请输入不同的新名称。";
    return;
  }
  edit.pending=true;
  $("metadata-save").disabled=$("metadata-pin").disabled=$("metadata-close").disabled=true;
  $("metadata-name").readOnly=true;
  $("metadata-result").textContent="正在写入并核对原生数据…";
  try {
    const result=await post("/api/native-metadata",{agent,kind,action,id,...change});
    const saved=result?.item, project=kind==="project";
    const savedId=project?saved?.path??saved?.id:saved?.session_id??saved?.id;
    if(result?.verified!==true || !saved || (savedId!=null && savedId!==id) ||
       (saved.agent!=null && saved.agent!==agent) || (saved.kind!=null && saved.kind!==kind) ||
       (renaming?nativeName(saved)!==change.name:saved.pinned!==change.pinned)) {
      throw new Error(result?.reason||errorText(result)||"后端未确认原生数据已写入并回读，显示未更改。");
    }
    if(metadataEdit!==edit || selected?.id!==agent || edit.rows!==rows) return;
    const index=project?nativeProjects:nativeSessions;
    const updated={...item,...saved};
    if(renaming) updated.name=nativeName(saved);
    index.set(id,updated);
    const byAgent=state.native_metadata_by_agent??={};
    const target=byAgent[agent]??={};
    target[project?"projects":"sessions"]=Object.fromEntries(index);
    if(project) {
      renderProjectFilter();
      workspaceOptions();
    } else {
      const row=rows.find(row=>row.session_id===id);
      if(renaming) {
        if(row) row.title=updated.name;
        if(session?.session_id===id) $("heading").textContent=session.title=updated.name;
      } else if(row) row.pinned=saved.pinned;
    }
    renderSessions();
    $("metadata-dialog").close();
    notice("原生"+(project?"项目":"会话")+"已更新并回读确认。");
  } catch(e) {
    $("metadata-result").textContent=e.message;
  } finally {
    edit.pending=false;
    $("metadata-save").disabled=$("metadata-pin").disabled=$("metadata-close").disabled=false;
    $("metadata-name").readOnly=false;
  }
}
$("metadata-form").onsubmit=e=>{ e.preventDefault(); return saveMetadata("rename"); };
$("metadata-pin").onclick=()=>saveMetadata("pin");
$("metadata-close").onclick=()=>$("metadata-dialog").close();
$("metadata-dialog").oncancel=e=>{ if(metadataEdit?.pending) e.preventDefault(); };
$("metadata-dialog").onclose=()=>{ metadataEdit=null; };
async function openSession(row) {
  if(running) return notice("请先停止当前任务");
  session={...row,cwd:nativeSessions.get(row.session_id)?.path||row.cwd}; messageOffset=0;
  resetDraft(); renderModels();
  const cwd=session.cwd || projectOf(row);
  $("workspace").value=cwd;
  if(!$("workspace").value) {
    for(const option of [...$("workspace").options]) if(!option.value && !option.dataset.path) option.remove();
    $("workspace").prepend(new Option("授权原目录或切换目录",""));
    $("workspace").value="";
  }
  updatePickerTitles(); renderSendState();
  $("messages").replaceChildren();
  $("more-messages").hidden=true;
  $("heading").textContent=sessionTitle(row);
  $("state").textContent="就绪";
  notice();
  $("mode").textContent=selected.name+"  /  "+projectName(projectOf(row));
  showHistory(false);
  renderSessions();
  await loadMessages();
}
function sessionEntry(row) {
  const entry=document.createElement("div"), title=sessionTitle(row);
  entry.className="session-entry";
  const link=button("",()=>openSession(row),"session"+(session?.id===row.id?" active":""));
  const name=document.createElement("strong"), date=document.createElement("small");
  name.textContent=title;
  link.title=title+" · "+projectOf(row);
  date.textContent=new Date(row.updated*1000).toLocaleDateString();
  link.append(name,date);
  const item={...row,...nativeSessions.get(row.session_id)};
  entry.append(link,itemActions("session",row.session_id,title,item));
  return entry;
}
function projectGroup(path,items,showPath) {
  const group=document.createElement("details"), summary=document.createElement("summary");
  const name=projectName(path), heading=document.createElement("strong"), count=document.createElement("small");
  group.className="project-group";
  group.open=Boolean($("search").value.trim()) || !collapsedProjects.has(path);
  group.ontoggle=()=>{
    if(!group.isConnected) return;
    if(group.open) collapsedProjects.delete(path);
    else collapsedProjects.add(path);
  };
  const folder=document.createElement("span");
  folder.className="folder-icon";
  folder.setAttribute("aria-hidden","true");
  heading.textContent=name;
  summary.title=path;
  count.textContent=items.length||"";
  if(items.some(row=>row.id===session?.id)) summary.classList.add("current");
  summary.append(folder,heading,count);
  if(showPath && name!==path) {
    const hint=document.createElement("small");
    hint.className="project-path";
    hint.textContent=path;
    summary.append(hint);
  }
  const container=document.createElement("div");
  group.append(summary);
  const showAll=$("search").value.trim() || items.length<=5;
  const visible=showAll?items:items.slice(0,5);
  if(!showAll) {
    const current=items.find(row=>row.id===session?.id);
    if(current && !visible.includes(current)) visible.push(current);
  }
  for(const row of visible) group.append(sessionEntry(row));
  if(visible.length<items.length) {
    const more=button("展开显示",()=>{
      more.remove();
      for(const row of items) if(!visible.includes(row)) group.append(sessionEntry(row));
    },"subtle");
    group.append(more);
  }
  if(path!=="未分组" && path!=="未指定项目") {
    const create=button("＋",()=>startInProject(path),"project-new");
    create.title="在「"+name+"」新建对话";create.setAttribute("aria-label",create.title);
    container.append(create);
  }
  container.className="project-entry";
  container.append(group,itemActions("project",path,name,nativeProjects.get(path)||{}));
  return container;
}
function emptyList(text) {
  const empty=document.createElement("p");
  empty.className="empty-list";
  empty.textContent=text;
  return empty;
}
function renderSessions() {
  const filter=$("search").value.toLowerCase().trim(), project=$("project-filter").value;
  const pinned=$("pinned-items"), projects=$("project-items");
  pinned.replaceChildren();
  projects.replaceChildren();
  const groups=new Map(), names=new Map(), sections=new Map();
  const pins=new Set(desktop.pinned||[]), shortcuts=new Map();
  $("custom-sections").replaceChildren();
  for(const path of allProjects()) {
    const name=projectName(path);
    names.set(name,(names.get(name)||0)+1);
    if(!project || path===project) groups.set(path,[]);
  }
  for(const row of rows) {
    const path=projectOf(row);
    if(!groups.has(path)) continue;
    if(filter && ![sessionTitle(row),row.session_id,projectName(path),path].join(" ").toLowerCase().includes(filter)) continue;
    const native=nativeSessions.get(row.session_id);
    if(pins.has(row.session_id) || ["置顶","Pinned"].includes(native?.section?.name) || (native?.pinned??row.pinned)===true) {
      shortcuts.set(row.session_id,row);
      continue;
    }
    if(native?.section) {
      const {id,name}=native.section;
      if(!sections.has(id)) sections.set(id,{name,items:[]});
      sections.get(id).items.push(row);
      continue;
    }
    groups.get(path).push(row);
  }
  for(const id of new Set([...pins,...shortcuts.keys()])) {
    if(shortcuts.has(id)) pinned.append(sessionEntry(shortcuts.get(id)));
  }
  for(const {name,items} of sections.values()) {
    const section=document.createElement("details"), summary=document.createElement("summary");
    section.className="session-section"; section.open=true; summary.textContent=name;
    section.append(summary,...items.map(sessionEntry)); $("custom-sections").append(section);
  }
  for(const [path,items] of groups) {
    if(!items.length && !nativeProjects.has(path)) continue;
    const order=nativeProjects.get(path)?.thread_order || [];
    const rank=new Map(order.map((id,index)=>[id,index]));
    if(order.length) items.sort((a,b)=>(rank.get(a.session_id)??Infinity)-(rank.get(b.session_id)??Infinity));
    const name=projectName(path);
    if(filter && !items.length && !(name+" "+path).toLowerCase().includes(filter)) continue;
    const target=nativeProjects.get(path)?.pinned===true?pinned:projects;
    target.append(projectGroup(path,items,names.get(name)>1));
  }
  pinned.parentElement.hidden=!pinned.children.length;
  if(!projects.children.length) projects.append(emptyList(filter||project?"没有匹配的项目":"暂无其他项目"));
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
let files=[];
function renderFiles() {
  const container=$("attachments"); container.replaceChildren();
  for(const file of files) {
    const remove=button(file.name+"  ×",()=>{
      files=files.filter(f=>f!==file); renderFiles();
    },"file-chip");
    remove.title="移除 "+file.name; remove.disabled=running;
    container.append(remove);
  }
}
function resetDraft() {
  files=[]; renderFiles(); $("prompt").value="";
  $("failed-draft").hidden=true; $("failed-text").value="";
}
function addFiles(incoming) {
  if(running || !selected) return notice("请先选择空闲的 Agent");
  const next=[...files,...incoming];
  if(next.length>6 || next.reduce((n,f)=>n+f.size,0)>6*1024*1024) return notice("最多 6 个附件，合计 6 MB");
  for(const file of incoming) {
    if(!file.size || /^(?:[.]env|auth[.]json$|credentials[.]json$)/i.test(file.name)) return notice("不能添加空文件或认证文件");
    if(/[.](?:png|jpe?g|webp)$/i.test(file.name)) {
      if(!options()?.includes("--image")) return notice("此命令没有提供原生图片入口");
    } else if(!$("file-input").accept.split(",").includes("."+file.name.split(".").pop().toLowerCase()) || file.size>262144)
      return notice("请添加 256 KB 以内的 UTF-8 文本或代码");
  }
  files=next; renderFiles(); notice();
}
$("file-input").onchange=e=>{addFiles([...e.target.files]); e.target.value="";};
$("choose-file").onclick=()=>{$("add-menu").hidePopover(); $("file-input").click();};
$("prompt").onpaste=e=>{if(e.clipboardData.files.length){e.preventDefault();addFiles([...e.clipboardData.files]);}};
$("composer").ondragover=e=>e.preventDefault();
$("composer").ondrop=e=>{e.preventDefault();addFiles([...e.dataTransfer.files]);};
function busy(value) {
  running=value;
  $("send").hidden=value;
  $("cancel").hidden=!value;
  $("retry-poll").hidden=true;
  $("cancel").disabled=!job;
  for(const id of ["add","model","workspace","effort","new","refresh"]) $(id).disabled=value;
  if(!value) {
    const effort=$("effort").value;
    renderModels($("model").value); renderEffort(effort);
  }
  renderFiles();
  $("state").textContent=value?"回复中":"就绪";
  renderSendState();
}
function finishSubmission(status,problem="") {
  const conflict=submission.conflict || problem===writerMessage;
  if(conflict) {
    status="failed";
    problem=writerMessage;
    submission.bubble?.remove();
  }
  if(status==="completed" && $("failed-text").value===submission.text) {
    $("failed-text").value="";
    $("failed-draft").hidden=true;
    $("failed-draft").open=false;
  } else if(status!=="completed") {
    const input=$("prompt");
    if(!input.value) input.value=submission.text;
    else if(input.value!==submission.text) {
      // Do not overwrite a new draft typed while the job was running.
      $("failed-text").value=submission.text;
      $("failed-draft").hidden=false;
    }
  }
  if(status==="completed") files=[];
  job=null; submission=null; draft=null; streamText="";
  busy(false);
  $("state").textContent=({completed:"已完成",failed:"执行失败",cancelled:"已停止",cancel_unconfirmed:"取消未确认"})[status]||status;
  if(problem) notice(problem);
}
let polling=false;
$("retry-poll").onclick=()=>poll();
async function poll() {
  if(!job || polling) return;
  polling=true;
  $("retry-poll").hidden=true;
  try {
    const r=await call("job_poll",{job_id:job,after:cursor});
    if(!["queued","running","completed","failed","cancelled","cancel_unconfirmed"].includes(r.status) ||
       (r.id && r.id!==job) || !Number.isInteger(r.cursor) || r.cursor<cursor || !Array.isArray(r.events)) throw new Error("状态未确认");
    if($("state").textContent==="连接中断") { $("state").textContent="回复中"; notice(); }
    const events=r.events;
    if(cursor && r.truncated_before>cursor+1) notice("事件缓冲区已截断；完整历史请在原生 Agent 中查看。");
    if(writerConflict(r)||events.some(e=>e.type==="error" && writerConflict(e))) {
      submission.conflict=true;
      notice(writerMessage);
    }
    for(const e of events) {
      if(submission.conflict) break;
      if(e.type==="session" && !session) {
        session={id:selected.id+":"+e.session_id,agent:selected.id,session_id:e.session_id,title:e.session_id,owned:true};
        $("mode").textContent="续聊 "+e.session_id;
      }
      if(e.type==="delta") { if(!draft) {draft=message("assistant","");streamText="";} streamText+=e.text; draft.replaceChildren(); renderBody(draft,streamText); }
      if(e.type==="message") {
        if(e.snapshot && draft) { draft.replaceChildren(); renderBody(draft,e.text); draft=null; streamText=""; }
        else message("assistant",e.text);
      }
      if(e.type==="error") message("error",errorText(e)||"执行失败");
    }
    cursor=r.cursor;
    if(["queued","running"].includes(r.status)) setTimeout(poll,450);
    else finishSubmission(r.status||"failed",errorText(r));
  } catch(e) {
    $("state").textContent="连接中断";
    $("retry-poll").hidden=false;
    notice("状态读取失败，任务可能仍在运行。恢复查询不会重复发送。"+e.message);
  } finally { polling=false; }
}
$("composer").onsubmit=async e=>{
  e.preventDefault();
  const problem=sendProblem();
  if(problem) { notice(problem); renderSendState(); return; }
  const text=$("prompt").value;
  if(!text.trim()) return notice("请说明希望 Agent 如何处理本次任务或附件");
  if(session&&!session.owned&&!selected.history_allowed) {
    notice("继续现有会话会读取历史。请先授权此 Agent 的历史读取。");
    return;
  }
  const args={agent:selected.id,message:text,workspace:$("workspace").value,session_id:session?.session_id};
  const model=$("model").value;
  if(model) args.model=model;
  if(!$("effort").hidden && $("effort").value) {
    args.model=model||sessionModel(); args.effort=$("effort").value;
  }
  submission={text,conflict:false};
  busy(true);
  try {
    if(files.length) args.attachments=await Promise.all(files.map(async file=>({
      name:file.name,data:String(await readImage(file)).split(",")[1]
    })));
    const result=await call("message_send",args);
    if(writerConflict(result)||!result.job_id) throw new Error(errorText(result)||"任务未启动");
    job=result.job_id; cursor=0;
    $("cancel").disabled=false;
    submission.bubble=message("user",[text,...files.map(file=>"＋ "+file.name)].join(String.fromCharCode(10))).parentElement;
    if($("prompt").value===text) $("prompt").value="";
    notice();
    return poll();
  } catch(error) { finishSubmission("failed",error.message); }
};
$("prompt").onkeydown=e=>{
  if(!e.shiftKey && e.key==="Enter" && !e.isComposing) {
    e.preventDefault();
    $("composer").requestSubmit();
  }
};
$("cancel").onclick=()=>call("job_cancel",{job_id:job}).catch(e=>notice(e.message));
$("add-workspace").onclick=async(value)=>{
  $("add-menu").hidePopover();
  try {
    const p=prompt("授权此环境的工作目录。WSL / Docker 请使用 Linux 绝对路径。",typeof value==="string"?value:session?.cwd||"");
    if(!p) return;
    const runtime=activeRuntime;
    const r=await post("/api/workspace",{path:p,runtime_id:runtime});
    await refresh();
    if(runtime===activeRuntime && state.workspace_by_runtime?.[runtime]?.includes(r.workspace)) {
      $("workspace").value=r.workspace;
      updatePickerTitles();
      renderSendState();
    }
  } catch(e) { notice(e.message); }
};
function startInProject(path) {
  if(running) return;
  newConversation(); showHistory(false);
  $("workspace").value=path;
  if(!$("workspace").value) {
    $("workspace").prepend(new Option("请授权项目目录","")); $("workspace").value="";
    $("add-workspace").onclick(path);
  }
  updatePickerTitles(); renderSendState(); $("prompt").focus();
}
$("refresh").onclick=refresh;
$("new").onclick=()=>{ newConversation(); showHistory(false); };
$("search").oninput=renderSessions;
$("project-filter").onchange=renderSessions;
$("runtime").onchange=()=>{
  if(running) { $("runtime").value=activeRuntime; return notice("请先等待或停止当前环境的任务"); }
  activeRuntime=$("runtime").value;
  clearSelection();
  renderAgents();
  renderAgentVisibility();
  const first=state.agents.find(a=>a.runtime_id===activeRuntime && isAgentVisible(a));
  if(first) return selectAgent(first).catch(e=>notice(e.message));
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
  control.textContent="◧";
  if(matchMedia("(max-width: 760px)").matches && collapsed) showHistory(false);
  if(!save) return;
  try {
    if(collapsed) localStorage.setItem("magpie-sidebar-collapsed","1");
    else localStorage.removeItem("magpie-sidebar-collapsed");
  } catch(e) { notice("无法保存侧栏设置："+e.message); }
}
$("collapse-sidebar").onclick=()=>matchMedia("(max-width: 760px)").matches?showHistory(false):setSidebarCollapsed(true);
$("add-menu").onbeforetoggle=e=>{
  if(e.newState!=="open") return;
  const rect=$("add").getBoundingClientRect();
  $("add-menu").style.left=Math.max(8,Math.min(rect.left,innerWidth-260))+"px";
  $("add-menu").style.bottom=innerHeight-rect.top+8+"px";
};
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
loadAppearance();
fetchStatus().then(()=>{
  const first=state?.agents.find(a=>(a.runtime_id||"local")===activeRuntime && isAgentVisible(a));
  if(first && !selected) return selectAgent(first);
  if(!selected) newConversation();
}).catch(e=>notice(e.message));
