'use strict';
const columns=[
  ['intent','意图','data.intent'],['tools_used','工具名数组','data.tools'],
  ['request_id','请求编号','request_id'],['model','模型','model'],
  ['input_tokens','输入 Token','usage.prompt_tokens'],['output_tokens','输出 Token','usage.completion_tokens']
];
const online=s=>['http','dmp'].includes(s);
let profiles=[];
async function agentPage(){
  main.innerHTML='<p>正在读取配置…</p>';
  try{
    profiles=await api('/api/profiles');
    if(page!=='agents')return;
    main.innerHTML=`<div class="page-head"><div><div class="eyebrow">HTTP · 仅限本机测试环境</div><h1>Agent 接入</h1></div></div>
    <div class="adapter-grid">
     <section class="panel"><div class="adapter-meta"><span>DMP</span>专用适配器</div><h2>Data Middle Platform</h2>
       <p>发送对话请求，用同一请求编号获取执行节点与工具调用。可评估意图、工具选择和响应时间。</p>
       <button data-connect="dmp" class="soft">配置 DMP 接口 →</button></section>
     <section class="panel"><div class="adapter-meta"><span>JSON</span>通用适配器</div><h2>自定义 HTTP 接口</h2>
       <p>指定消息键和回复路径，可选映射意图、工具名、请求编号与用量。支持同时比较两个版本。</p>
       <button data-connect="http" class="soft">配置 HTTP 接口 →</button></section>
    </div>
    <div class="panel"><div class="section-head"><h2>已保存配置 <small>${profiles.length}</small></h2><span class="muted">本机保存 · 不保存访问令牌</span></div>
    ${profiles.map((p,i)=>`<div class="profile-row"><div><strong>${html(p.name)}</strong><div class="muted">${p.suite==='http'?'HTTP':'DMP'}　·　${p.cases.length} 条　·　${html(p.v1)}</div></div>
      <div class="actions"><button data-forget="${i}">移除</button><button data-profile="${i}">使用配置</button></div></div>`).join('')||'<div class="empty">在接口设置中点击「保存配置」，即可在这里复用测试集和字段映射。</div>'}</div>`;
  }catch(err){main.textContent=err.message;}
}
function setupMapping(){
  return `<details class="mapping"><summary>扩展字段映射（可选）</summary><div class="mapping-grid">
    ${columns.map(([key,label,path])=>`<label>${label}<input id="map-${key}" placeholder="${path}"></label>`).join('')}
    </div><p class="muted">填写点分隔路径，支持数字下标。工具必须是字符串数组。留空的字段不采集。</p></details>`;
}
function configure(form,suite,example,profile){
  const dmp=suite==='dmp',remote=online(suite);
  $('#custom').hidden=!remote;
  $('#save-profile').hidden=!remote;
  if(!remote)return;
  const p=profile || (dmp?{name:'DMP 电商助手',v1:'http://127.0.0.1:8003/chat',v2:'',cases:example}:
    {name:'客服接口回归测试',v1:'http://127.0.0.1:8999/chat',v2:'http://127.0.0.1:8999/v2/chat',field:'message',path:'data.answer',cases:example});
  for(const key of ['name','v1','v2','field','path','token'])form.elements.namedItem(key).value=p[key]||'';
  form.elements.namedItem('cases').value=JSON.stringify(p.cases,null,2);
  for(const [key] of columns)$('#map-'+key).value=p.mapping?.[key]||'';
  $('#field-setup').hidden=dmp;
  $('#credential-label').textContent=dmp?'X-Access-Token（可选，不保存）':'Bearer Token（可选，不保存）';
  $('#connection-intro').textContent=dmp?'请使用已获授权的本机测试服务。实际模型可能计费，调试前请检查工具权限。':'示例需先运行 python examples/echo_agent.py。请勿连接会触发真实操作的服务。';
  $('#intro').textContent=dmp?'POST /chat 返回后按 request_id 查询链路及工具详情，每条用例使用独立会话。':'每条用例发送一次 POST。配置字段映射后可检查接口上报的意图和工具名。';
}
function payload(form){
  const data=Object.fromEntries(new FormData(form));
  if(!online(data.suite))return data;
  if(data.suite==='http'){
    const pairs=columns.map(([k])=>[k,$('#map-'+k).value.trim()]);
    data.mapping=Object.fromEntries(pairs.filter(([,v])=>v));
  }else{delete data.field;delete data.path;}
  try{data.cases=JSON.parse(data.cases);}catch{throw Error('测试用例不是有效的 JSON。');}
  return data;
}
function statsTable(r){
  if(!online(r.suite))return '';
  const score=m=>!m.total?'未设标准':m.known===0?'待核实':`${m.rate}% · ${m.passed}/${m.known}`;
  return `<div class="panel performance">
    <div class="stat-table"><table><thead><tr><th>版本</th><th>有效响应</th><th>意图命中</th><th>工具约束通过</th><th>P95 响应</th><th>输入 / 输出 Token</th></tr></thead>
    <tbody>${r.versions.map(v=>{
      const m=r.metrics[v];
      return `<tr><th>${v.toUpperCase()}</th><td>${m.responses}/${r.total}</td>
      <td>${score(m.intent)}${m.intent.total>m.intent.known?` <small>待核 ${m.intent.total-m.intent.known}</small>`:''}</td>
      <td>${score(m.tools)}${m.tools.total>m.tools.known?` <small>待核 ${m.tools.total-m.tools.known}</small>`:''}</td>
      <td>${m.p95_ms==null?'—':m.p95_ms+' ms'}</td>
      <td>${m.token_samples?`${m.input_tokens} / ${m.output_tokens} <small>${m.token_samples} 条</small>`:'未提供'}</td></tr>`;
    }).join('')}</tbody></table></div>
    <div class="muted">意图与工具只统计有标准且可判定的样本。P95 按有效回复计时，不含后续链路采集。</div></div>`;
}
function waterfall(spans){
  if(!spans?.length)return '';
  const byId=new Map(spans.map(s=>[s.id,s]));
  function depth(span){
    let d=0;
    while(span?.parent_id && d<5){
      span=byId.get(span.parent_id);
      if(!span)break;
      d++;
    }
    return d;
  }
  const num=v=>Number.isFinite(v)?Math.max(v,0):0;
  const end=Math.max(0.001,...spans.map(s=>num(s.start_ms)+num(s.duration_ms)));
  return `<h3>执行时间轴 <small>${spans.length} 个节点</small></h3>
    <div class="waterfall"><div class="axis"><span>节点 / 毫秒</span><span>0</span><span>${+end.toFixed(2)} ms</span></div>
    ${[...spans].sort((a,b)=>num(a.start_ms)-num(b.start_ms)).map(s=>{
      const left=100*num(s.start_ms)/end,width=100*num(s.duration_ms)/end;
      const tone=['failed','error','timeout'].includes(s.status)?'problem':s.kind==='tool'?'tool':['llm','model'].includes(s.kind)?'model':'normal';
      return `<details><summary><span class="span-name" style="padding-left:${depth(s)*7}px">${html(s.name||s.kind)}</span>
       <span class="scale"><i class="${tone}" style="left:${left}%;width:${width}%"></i></span>
       <span>${+num(s.duration_ms).toFixed(2)}</span></summary>
       <div class="span-details">${html(s.name)} · ${html(s.kind)} · ${html(s.status)}<br>开始 +${num(s.start_ms)} ms　耗时 ${num(s.duration_ms)} ms<br>节点 ${html(s.id)}　父节点 ${html(s.parent_id||'无')}</div></details>`;
    }).join('')}</div>`;
}
function evidence(o){
  if(!online(r.suite)||r.level==='reply'||o.error)return '';
  const pairs=[['识别意图',o.intent],['工具清单',o.tools_used?.join('、')??null],['模型',o.model],['执行状态',o.execution_status],['服务耗时',Number.isFinite(o.latency_ms)?o.latency_ms+' ms':null],['请求编号',o.request_id]];
  return `<div class="observations">${pairs.filter(([,x])=>x!=null).map(([k,v])=>`<span>${k}</span><div>${html(v||'无')}</div>`).join('')}</div>
    ${o.warnings?.length?`<div class="hint">${html(o.warnings.join(' '))}</div>`:''}
    ${waterfall(o.spans)}`;
}
