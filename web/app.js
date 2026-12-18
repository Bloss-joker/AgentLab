'use strict';
const $=s=>document.querySelector(s), main=$('#main'), modal=$('#dialog');
const html=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const show=v=>html(v==null?'未提供':(typeof v==='object'?JSON.stringify(v):String(v)));
const titles={pass:'通过',fail:'失败',unknown:'待核实',fixed:'已修复',regressed:'新退化',stable:'均通过',unresolved:'仍失败',ok:'成功',timeout:'超时',error:'异常'};
const tag=(key,label=titles[key])=>`<span class="tag ${key}">${html(label)}</span>`;
const dt=stamp=>new Date(stamp).toLocaleString('zh-CN',{hour12:false});
const pct=v=>v+'%';
let suites=[],runs=[],r,selected=0,filter='all',page='report',version='v1',busy=false,timer,requestSerial=0;
const sleep=n=>new Promise(resolve=>setTimeout(resolve,n));
function note(msg){
  const t=$('#toast'); t.textContent=msg;t.hidden=false;
  clearTimeout(timer);timer=setTimeout(()=>t.hidden=true,4500);
}
async function api(path,body){
  const res=await fetch(path,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{});
  const data=await res.json();
  if(!res.ok)throw Error(data.error||'请求失败');
  return data;
}
function nav(p){
  page=p;
  document.querySelectorAll('[data-page]').forEach(b=>b.classList.toggle('active',b.dataset.page===p));
  if(p==='report') render();
  if(p==='agents')agentPage();
  if(p==='history') historyPage();
  if(p==='cases') casesPage();
}
async function load(id,level,keep=false){
  const order=++requestSerial;
  const data=await api('/api/runs/'+id+(level?'?level='+level:''));
  if(order!==requestSerial)return;
  r=data;
  if(!keep||selected<0){selected=0;version='v1';}
  filter='all'; nav('report');
}
function meter(n,label,color){
  return `<div class="meter"><span>${label}</span><div><i class="${color}" style="width:${n}%"></i></div><b>${pct(n)}</b></div>`;
}
function render(){
  if(!r)return;
  const a=r.stats.v1,b=r.stats.v2||a,c=r.changes,external=online(r.suite),replay=r.suite==='replay';
  const top=r.paired?'版本对比':'单版本评测';
  const gate=r.gate==='pass'?'全部通过':r.gate==='unknown'?'证据不足':'有失败项';
  main.innerHTML=`<div class="page-head"><div>
    <div class="eyebrow">${r.recording?'历史回放 · 本次未发起新请求':external?(r.suite==='dmp'?'DMP · 对话与链路':'本地 HTTP · 自定义映射'):replay?'导入记录 · 由提供方采集证据':'内置实验 · 离线规则模拟'}　 /　 ${dt(r.created)}</div>
    <h1>${html(r.name)} <span>·</span> ${top}</h1>
    </div><div class="actions"><button data-do="export">↓ 导出报告</button>
    <button data-do="rerun" class="soft">${external?'配置新一轮':replay?'导入新记录':'↻ 重新运行'}</button></div></div>
    <div class="panel metrics">
    <div class="bars"><div class="label">通过率 <em>通过数 / 全部用例</em></div>
      ${meter(a.pass_rate,r.paired?'V1 基线':'V1','base')}
      ${r.paired?meter(b.pass_rate,'V2 候选','best'):''}</div>
    <div><div class="label">${r.paired?'候选通过':'通过用例'}</div><div class="number">${b.passed}<small> / ${r.total}</small></div>
      ${tag(r.gate,gate)}</div>
    <div><div class="label">${r.paired?'修复 / 退化':'失败用例'}</div><div class="number">${r.paired?`<b class="good">${c.fixed}</b><small> / </small><b class="bad">${c.regressed}</b>`:b.failed}</div>
      <em>${r.paired?'逐条比较同一用例':'未满足回复要求'}</em></div>
    <div><div class="label">${r.paired?'候选可判定率':'可判定率'}</div><div class="number">${pct(b.coverage)}</div><em>待核实 ${b.unknown} 条</em></div></div>
    <div class="switchrow"><div class="seg" aria-label="证据范围">
      ${[['reply','仅回复'],['trace','含工具记录'],['state','含结果校验']].map(([key,label])=>`<button data-level="${key}" aria-pressed="${r.level===key}" ${r.maximum==='reply'&&key!=='reply'||r.maximum==='trace'&&key==='state'?'disabled':''}>${label}</button>`).join('')}</div>
    <span class="muted">${external?'外部接口提供执行证据，不代表业务操作已生效。':replay?'使用导入者提供的核验状态，未连接业务系统复查。':r.level==='state'?'按独立业务状态验收，切换证据不会重跑。':'证据不足单列为待核实，不计作通过。'}</span></div>
    ${statsTable(r)}
    <div class="layout"><section class="panel list" id="list"></section>
    <section class="panel detail" id="detail"></section></div>
    <footer>数据集版本 ${r.dataset}　·　实验 ${r.id}　·　${external?'仅使用本机接口':replay?'按导入的两版证据判分':'每条用例独立初始化环境，每个版本运行一次'}</footer>`;
  renderRows(); detail();
}
function matches(row){
  if(filter==='all')return true;
  if(filter==='failed')return row.results[r.paired?'v2':'v1'].verdict==='fail';
  return row.change===filter;
}
function renderRows(){
  const head=r.paired?'用例对比':'用例结果';
  let options=[['all','全部用例'],['failed',r.paired?'候选失败':'失败'],['unknown','待核实']];
  if(r.paired)options.splice(1,0,['fixed','已修复'],['regressed','新退化']);
  const rows=r.rows.map((row,i)=>{
    if(!matches(row))return '';
    return `<button class="case-row ${r.paired?'paired':''} ${i===selected?'sel':''}" data-index="${i}" aria-pressed="${i===selected}">
      <span><small>${html(row.case.id)} · ${html(row.case.category)}</small><b>${html(row.case.name)}</b></span>
      ${r.versions.map(v=>tag(row.results[v].verdict)).join('')}
      ${r.paired?tag(row.change):''}</button>`;
  }).join('');
  $('#list').innerHTML=`<div class="section-head"><h2>${head}<small> ${r.rows.filter(matches).length}</small></h2>
    <select aria-label="筛选用例" id="filter">${options.map(([v,t])=>`<option value="${v}" ${filter===v?'selected':''}>${t}</option>`).join('')}</select></div>
    <div class="case-row col-head ${r.paired?'paired':''}"><span>测试任务</span><span>V1</span>${r.paired?'<span>V2</span><span>变化</span>':''}</div>
    ${rows||'<div class="empty">此筛选下没有用例</div>'}`;
  $('#filter').onchange=ev=>{
    filter=ev.target.value;
    selected=r.rows.findIndex(matches);version=['failed','regressed'].includes(filter)&&r.paired?'v2':'v1';renderRows();detail();
  };
}
function detail(){
  const row=r.rows[selected],el=$('#detail');
  if(!row){el.innerHTML='<div class="empty">选择其他筛选条件查看详情</div>';return;}
  const item=row.results[version],o=item.observation;
  const trace=o.trace||[];
  const diag=`<div class="diagnosis ${item.verdict}"><b>${html(item.diagnosis)}</b>${item.suggestion?`<div>${html(item.suggestion)}</div>`:''}</div>`;
  el.innerHTML=`<div class="section-head"><h2>${html(row.case.id)} <span>·</span> 运行详情</h2>
      <div class="seg compact">${r.versions.map(v=>`<button data-ver="${v}" aria-pressed="${v===version}">${v.toUpperCase()} ${titles[row.results[v].verdict]}</button>`).join('')}</div></div>
    <div class="inside"><div class="prompt"><span>用户</span><div>${html(row.case.prompt)}</div>
      <span>Agent</span><div>${html(o.error||o.reply||'空回复')}</div></div>
    ${diag}
    ${evidence(o)}
    ${trace.length?`<h3>工具调用 <small>${trace.length} 步</small></h3><div class="trace">${trace.map((t,i)=>`<details><summary><i>${i+1}</i><code>${html(t.name)}</code>${t.write?'<em>写入</em>':''}${tag(t.status,titles[t.status]||t.status)}</summary><pre>${html(JSON.stringify({输入:t.input,输出:t.output},null,2))}</pre></details>`).join('')}</div>`:''}
    <h3>验收依据 <small>${item.checks.length} 项</small></h3>
    ${item.checks.map(c=>`<details class="check"><summary>${tag(c.verdict)}<span>${html(c.label)}</span></summary><div class="check-body">${html(c.reason)}<div>期望　${show(c.expected)}<br>实际　${show(c.actual)}</div></div></details>`).join('')||'<p class="muted">本次没有可用的验收记录。</p>'}
    ${o.state?`<details class="state"><summary>${r.suite==='replay'?'导入的业务状态':'独立读取的最终状态'}</summary><pre>${html(JSON.stringify(o.state,null,2))}</pre></details>`:''}
    ${Number.isFinite(o.elapsed_ms)?`<div class="time">${online(r.suite)?'请求耗时':r.suite==='replay'?'记录耗时':'模拟程序耗时'} ${o.elapsed_ms.toFixed(3)} ms</div>`:''}</div>`;
}
function historyPage(){
  main.innerHTML=`<div class="page-head"><div><div class="eyebrow">本地 SQLite · 最近 100 次实验</div><h1>历史记录</h1></div></div>
    <div class="panel records">${runs.map(run=>{
      const s=run.stats.v2||run.stats.v1;
      return `<button data-run="${run.id}"><div><strong>${html(run.name)}</strong><small>${dt(run.created)}　·　${run.id}</small></div>
        <span>${run.total} 条</span><span>${run.paired?pct(run.stats.v1.pass_rate)+' → ':''}${pct(s.pass_rate)}</span>${tag(run.gate,run.gate==='fail'?'有失败项':titles[run.gate])}<b>›</b></button>`;
    }).join('')}</div>`;
}
function casesPage(){
  main.innerHTML=`<div class="page-head"><div><div class="eyebrow">离线规则模拟 · 可重复执行</div><h1>用例库</h1></div><button data-do="connect">接入本机 HTTP</button></div>
    <section class="panel suite"><div class="section-head"><h2>DMP 电商助手 <small>4 条 · 历史记录</small></h2>
    <button data-run="dmp-sample" class="soft">查看链路回放</button></div>
    <div class="inside">真实 DMP 编排与追踪，模型和电商工具采用本地替身。回放仅对已有记录重新判分，不调用模型。</div></section>
    ${suites.map(s=>`<section class="panel suite"><div class="section-head"><h2>${html(s.name)} <small>${s.cases.length} 条</small></h2><button class="soft" data-suite="${s.id}">运行对比</button></div>
      <div class="inside"><p class="muted">${html(s.description)}</p>
      ${s.cases.map(c=>`<details class="library"><summary><code>${html(c.id)}</code><strong>${html(c.name)}</strong></summary>
        <p>${html(c.prompt)}</p><pre>${html(JSON.stringify({预期状态:c.expected,附加规则:c.rules},null,2))}</pre></details>`).join('')}</div></section>`).join('')}`;
}
let example;
async function startDialog(target,profile=null){
  const dmpCases=await api('/dmp.json');
  if(busy)return;
  if(!example)example=await api('/example.json');
  modal.innerHTML=`<div class="section-head"><h2>新建评测</h2><button class="close" data-do="close" aria-label="关闭">×</button></div>
    <form id="setup" autocomplete="off">
      <label>评测对象<select name="suite" id="which">${suites.map(s=>`<option value="${s.id}">${html(s.name)} · ${s.cases.length} 条内置用例</option>`).join('')}<option value="http">本机 HTTP Agent</option><option value="dmp">Data Middle Platform · 链路采集</option><option value="replay">导入运行记录 · JSON</option></select></label>
      <p class="muted" id="intro"></p>
      <div id="replay-box" hidden>
        <div class="hint">仅导入已脱敏的双版本记录。请从独立业务环境采集最终状态，平台不验证数据来源。空缺的证据标记为待核实。导入后会保存在本机。</div>
        <label>选择 JSON 文件（最大 160 KB）<input type="file" accept=".json" id="replay-file"></label>
        <button type="button" id="replay-demo">载入工单示例</button>
        <label>双版本运行记录<textarea id="replay-text" rows="10" spellcheck="false"></textarea></label>
      </div>
      <div id="custom" hidden>
        <div class="hint" id="connection-intro"></div>
        <label>实验名称<input name="name" value="客服接口回归测试" maxlength="60"></label>
        <label>V1 地址<input name="v1" value="http://127.0.0.1:8999/chat"></label>
        <label>V2 地址（可留空）<input name="v2" value="http://127.0.0.1:8999/v2/chat"></label>
        <div id="field-setup"><div class="fields"><label>请求键<input name="field" value="message"></label><label>回复字段路径<input name="path" value="data.answer"></label></div>
        ${setupMapping()}</div>
        <label><span id="credential-label">访问令牌</span><input type="password" name="token" autocomplete="new-password"></label>
        <label>测试用例 · JSON 数组<textarea rows="7" name="cases" spellcheck="false">${html(JSON.stringify(example,null,2))}</textarea></label>
        <details class="mapping"><summary>验收字段说明</summary>
          <p>contains / forbidden_contains 为必含词 / 禁词数组。expected_intent 是意图名，expected_tools / forbidden_tools 为必用 / 禁用工具数组，max_latency_ms 是响应时间上限。可按需组合。</p></details>
        <div class="hint">使用隔离接口和脱敏数据。问题、回复和筛选后的链路证据会保存在本机。保存配置时不保存访问令牌。</div>
        <button type="button" id="save-profile">保存配置</button><span id="saved" class="good" role="status"></span>
      </div>
      <div class="bad" id="form-error" role="alert"></div>
      <div class="actions"><button type="button" data-do="close">取消</button><button type="submit" class="primary">开始评测</button></div>
    </form>`;
  const select=$('#which');
  if(target)select.value=target;
  $('#replay-demo').onclick=async()=>{ $('#replay-text').value=JSON.stringify(await api('/replay.json'),null,2); };
  $('#replay-file').onchange=async ev=>{
    const f=ev.target.files[0];if(!f)return;
    $('#replay-text').value='';
    if(f.size>160000){$('#form-error').textContent='请选择 160 KB 以内的文件。';return;}
    $('#replay-text').value=await f.text();$('#form-error').textContent='';
  };
  select.onchange=()=>{
    $('#form-error').textContent='';
    $('#replay-box').hidden=select.value!=='replay';
    $('#intro').hidden=select.value==='replay';
    $('#saved').textContent='';
    $('#intro').textContent=suites.find(s=>s.id===select.value)?.description||'';
    configure($('#setup'),select.value,select.value==='dmp'?dmpCases:example,profile);
    profile=null;
  };
  select.onchange();
  $('#save-profile').onclick=async()=>{
    try{
      const p=payload($('#setup'));
      await api('/api/profiles',p);
      $('#form-error').textContent='';$('#saved').textContent=' 已保存至 Agent 接入';
      if(page==='agents')agentPage();
    }catch(err){$('#form-error').textContent=err.message;}
  };
  $('#setup').onsubmit=async ev=>{
    ev.preventDefault();
    let data;
    try{data=payload(ev.currentTarget);}catch(err){$('#form-error').textContent=err.message;return;}
    if(data.suite==='replay'){
      const submit=$('#setup .primary');submit.disabled=true;
      try{
        const content=JSON.parse($('#replay-text').value);
        const {run}=await api('/api/replay',content);
        runs=await api('/api/runs');await load(run);modal.close();note('已按导入证据完成判分');
      }catch(err){$('#form-error').textContent=err instanceof SyntaxError?'请载入或填写有效的 JSON。':err.message;}
      finally{submit.disabled=false;}
      return;
    }
    if(online(data.suite)){
      return await start(data);
    }
    await start({suite:data.suite});
  };
  modal.showModal();
}
async function start(data){
  if(busy)return;
  busy=true;
  let job;
  try{
    job=(await api('/api/runs',data)).job;
  }catch(err){
    busy=false;
    if($('#form-error')&&modal.open)$('#form-error').textContent=err.message;
    else note(err.message);
    return;
  }
  modal.innerHTML='<div class="running"><h2>正在执行评测</h2><progress></progress><div id="progress"></div></div>';
  if(!modal.open)modal.showModal();
  try{
    for(;;){
      const status=await api('/api/jobs/'+job);
      if(status.status==='error')throw Error(status.message);
      const bar=$('progress');
      bar.max=status.total;bar.value=status.done;
      $('#progress').textContent=`已完成 ${status.done} / ${status.total} 次调用`;
      if(status.status==='done'){
        runs=await api('/api/runs');await load(status.run);note('评测已完成，记录已保存');break;
      }
      await sleep(400);
    }
  }catch(err){note(err.message);}finally{busy=false;modal.close();}
}
function download(){
  const blob=new Blob([JSON.stringify(r,null,2)],{type:'application/json'});
  const a=document.createElement('a');a.href=URL.createObjectURL(blob);
  a.download=`agentlab-${r.suite}-${r.id}-${r.level}.json`;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
}
modal.addEventListener('cancel',ev=>{if(busy)ev.preventDefault();});
modal.addEventListener('close',()=>{const token=modal.querySelector('[name="token"]');if(token)token.value='';});
document.addEventListener('click',async ev=>{
  const b=ev.target.closest('button');
  if(!b||b.disabled)return;
  const d=b.dataset;
  try{
    if(d.page){ if(d.page==='history')runs=await api('/api/runs');nav(d.page); }
    if(d.connect)await startDialog(d.connect);
    if(d.profile!=null){const p=profiles[+d.profile];await startDialog(p.suite,p);}
    if(d.forget!=null){
      const p=profiles[+d.forget];
      if(confirm('移除本机配置「'+p.name+'」？历史记录会保留。')){
        await api('/api/profiles/forget',{id:p.id});await agentPage();
      }
    }
    if(d.do==='new')await startDialog();
    if(d.do==='close')modal.close();
    if(d.do==='connect')await startDialog('http');
    if(d.do==='export')download();
    if(d.do==='rerun')['http','dmp','replay'].includes(r.suite)?await startDialog(r.suite):await start({suite:r.suite});
    if(d.run)await load(d.run);
    if(d.suite)await start({suite:d.suite});
    if(d.level)await load(r.recording?'dmp-sample':r.id,d.level,true);
    if(d.index!=null){
      selected=Number(d.index);version=r.rows[selected].change==='regressed'||filter==='failed'&&r.paired?'v2':'v1';
      renderRows();detail();
      if(innerWidth<880)$('#detail').scrollIntoView({behavior:'smooth'});
    }
    if(d.ver){version=d.ver;detail();}
  }catch(err){note(err.message);}
});
(async()=>{
  [suites,runs]=await Promise.all([api('/api/suites'),api('/api/runs')]);
  await load(runs[0].id);
})().catch(err=>main.textContent='读取失败，请确认服务仍在运行。'+err.message);
