const id=Number(params.get('id')), scope=params.get('library')==='1'?'library':'ledger';
const context={id,scope};
const endpoint=(action,extra={})=>'/api/family?'+qs({...context,action,...extra});
const files=(path,extra={})=>'/api/files?'+qs({...context,path,...extra});
const roles=['一年期定稿','前案比对','前案原文','公开版','授权版','审查','年费'];
let tab=[...roles,'原有 PDF'].includes(params.get('tab'))?params.get('tab'):roles[0],drafts,generation=0,uploadRole,legacy;
function node(type,text,cls){
  const n=document.createElement(type);if(text)n.textContent=text;if(cls)n.className=cls;return n;
}
function command(parent,label,call){
  const b=node('button',label);b.onclick=()=>Promise.resolve().then(call).catch(message);parent.append(b);return b;
}
function picker(label,options,selected,change){
  const select=node('select');select.setAttribute('aria-label',label);
  select.add(new Option(label,''));
  options.forEach((f,i)=>select.add(new Option(f.label,String(i),false, f.path===selected?.path && f.id===selected?.id && f.scope===selected?.scope)));
  select.onchange=()=>change(select.value===''?null:options[Number(select.value)]).catch(message);
  el('controls').append(select);
}
function offerUpload(role){
  command(el('controls'),'上传'+role,()=>{
    uploadRole=role;el('upload').accept=['一年期定稿','前案'].includes(role)?'.doc,.docx':['公开版','授权版'].includes(role)?'.pdf':'';
    el('upload').click();
  });
}
el('upload').onchange=async e=>{
  const items=[...e.target.files],role=uploadRole;e.target.value='';
  try{
    for(const f of items)await json(files(role,{action:'upload',name:f.name}),{method:'POST',body:f});
    await changed();
  }catch(error){await load();message(error);}
};
function paragraphs(target,lines){
  const paper=node('article','','paper');
  const outline=node('nav','','outline');
  const anchors=new Set();
  for(const line of lines){
    const p=node('p',line);paper.append(p);
    const heading=line.trim().replace(/\s+/g,' ').toUpperCase();
    let label=/^(摘要|说明书摘要|权利要求书|技术领域|背景技术|发明内容|附图说明|具体实施方式|ABSTRACT|CLAIMS|BACKGROUND|SUMMARY|DETAILED DESCRIPTION)[:：]?$/.test(heading)?line:'';
    if(!label && /^1[、.．]\s*(一种|一项|A |An )/i.test(line))label='权利要求';
    if(label && !anchors.has(label)){
      anchors.add(label);command(outline,label,()=>p.scrollIntoView({block:'start'}));
    }
  }
  if(anchors.size)paper.prepend(outline);
  target.replaceChildren(lines.length?paper:node('p','文档中没有可提取的正文。'));
}
async function choose(main,prior){
  await json(endpoint('select'),bodyOptions({main:main?.path||'',prior:prior?[prior.scope,prior.id,prior.path]:null}));await changed();
}
async function showDraft(ticket){
  const {main,prior,mains,files:all}=drafts;
  if(tab!=='前案原文')picker('选择一年期主稿',mains,main,f=>choose(f,prior));
  if(tab==='一年期定稿'){
    offerUpload('一年期定稿');
    if(main)await manuscriptView(main,ticket);
    else el('content').textContent=mains.length?'请选择这件专利的一年期主稿。':'上传一年期定稿（DOC 或 DOCX）后，在此阅读正文。';
    return;
  }
  picker('选择家族前案',all.filter(f=>!(f.id===id && f.scope===scope && f.path===main?.path)),prior,f=>choose(main,f));
  offerUpload('前案');
  if(tab==='前案原文'){
    if(prior)await manuscriptView(prior,ticket);
    else el('content').textContent='请选择或上传前案。';
    return;
  }
  if(!main || !prior){el('content').textContent='选择前案和一年期定稿以查看增删。';return;}

  const data=await json(endpoint('compare'));
  if(ticket!==generation)return;
  const paper=node('article','','paper');
  paper.append(node('p',data.changes.length?'红色删除线为前案删去的文字，绿色下划线为定稿新增的文字。':'两份主文档的段落文字相同。','muted'));
  for(const row of data.changes){
    const p=node('p');p.append(node('small','前案 '+(row.before||'—')+' / 定稿 '+(row.after||'—')+'\n','muted'));
    for(const [type,text] of row.parts)p.append(node(type==='same'?'span':type,text));
    paper.append(p);
  }
  el('content').replaceChildren(paper);
}
async function attachments(ticket){
  if(tab!=='原有 PDF')offerUpload(tab);
  const role=tab,tree=node('aside','','tree'),viewer=node('section'),box=node('div','','split');
  if(['审查','年费'].includes(role)){
    const manage=node('a','管理'+role+'目录','btn');
    manage.href='/files.html?'+qs({...context,path:role});
    el('controls').append(manage);
  }
  if(role==='年费' && scope==='ledger'){
    const feeData=await json('/api/fees');if(ticket!==generation)return;
    const fees=feeData.fees.filter(f=>f.patentId===id);
    const table=node('table');table.innerHTML='<thead><tr><th>费用</th><th>到期日</th><th>金额</th><th>状态</th></tr></thead><tbody>'+fees.map(f=>'<tr>'+[f.feeType,f.dueDate,[f.amount,f.currency].filter(v=>v!=null).join(' '),f.status].map(v=>'<td>'+escapeText(v)+'</td>').join('')+'</tr>').join('')+'</tbody>';
    if(fees.length)el('content').append(table);
  }
  let previewTicket=0;
  async function preview(file){
    const request=++previewTicket;viewer.replaceChildren();
    if(!file)return;
    const download=node('a','下载 '+file.name);download.download=file.name;
    download.href=file.original?(scope==='library'?'/api/reader':'/api/patents')+'/document/file?id='+id:files(file.path,{action:'download'});
    viewer.append(download);
    if(file.original || /\.(pdf|png|jpe?g|txt)$/i.test(file.name)){
      const frame=node('iframe','','preview');frame.title=file.name;frame.src=file.original?download.href:files(file.path,{action:'preview'});viewer.append(frame);
    }else if(/\.docx?$/i.test(file.name)){
      const data=await json(endpoint('word',{path:file.path}));if(request!==previewTicket)return;
      const text=node('div');paragraphs(text,data.paragraphs);viewer.append(text);
    }else if(/\.xlsx$/i.test(file.name)){
      const data=await json(endpoint('sheet',{path:file.path}));if(request!==previewTicket)return;
      for(const [name,rows] of Object.entries(data.sheets)){
        const group=node('details'),label=node('summary',name+'（预览前 200 行、40 列）'),table=node('table');
        group.open=viewer.querySelector('details')===null;
        for(const row of rows){const tr=table.insertRow();for(const value of row)tr.insertCell().textContent=value??'';}
        group.append(label,table);viewer.append(group);
      }
    }else viewer.append(node('p','此格式可下载后在本机打开。'));
  }
  if(['公开版','授权版','原有 PDF'].includes(role)){
    const pdfs=role==='原有 PDF'?[legacy]:(await json(files(role,{q:'.pdf'}))).items
      .filter(f=>!f.folder && /\.pdf$/i.test(f.name));
    if(ticket!==generation)return;
    if(!pdfs.length){el('content').textContent='尚无 PDF';return;}
    if(pdfs.length>1)picker('选择 PDF',pdfs.map(f=>({...f,label:f.path})),pdfs[0],preview);
    el('content').append(viewer);
    await preview(pdfs[0]);
    return;
  }
  el('content').append(box);box.append(tree,viewer);
  async function branch(parent,path,first=false){
    const rows=(await json(files(path))).items;
    if(ticket!==generation)return;
    const list=node('ul');parent.replaceChildren(list);
    for(const f of rows){
      const li=node('li');list.append(li);
      if(f.folder){
        const group=node('details'),label=node('summary',f.name),kids=node('div');group.append(label,kids);li.append(group);
        group.ontoggle=()=>{if(group.open)branch(kids,f.path).catch(message);};
      }else command(li,f.name,()=>preview(f));
    }
    if(first){
      if(!rows.length)parent.textContent='尚无文件';
      const file=rows.find(f=>!f.folder);
      if(file)await preview(file);
      else if(rows.length)viewer.textContent='展开目录并选择文件。';
    }
  }
  await branch(tree,role,true);
}
async function render(){
  const ticket=++generation;
  wordView?.drawing?.observer.disconnect();
  wordView=null;
  document.querySelector('.panel').classList.remove('drawing-panel');
  const url=new URL(location.href);
  url.searchParams.set('tab',tab);
  history.replaceState(null,'',url);
  el('tabs').replaceChildren();
  for(const name of [...roles,...(legacy?['原有 PDF']:[])]){
    const b=command(el('tabs'),name,()=>{
      tab=name;
      return render();
    });
    if(name===tab)b.setAttribute('aria-current','page');
  }
  el('msg').textContent='';el('controls').replaceChildren();el('content').replaceChildren();
  if(roles.slice(0,3).includes(tab))await showDraft(ticket);else await attachments(ticket);
}
let refreshId=0;
async function load(){
  const request=++refreshId;
  const [next,listing]=await Promise.all([json(endpoint('drafts')),json(files(''))]);
  if(request!==refreshId)return;
  wordCache.clear();
  drafts=next;
  const m=drafts.member;
  el('back').href='/?'+qs({family:m.family});
  el('manage').href='/files.html?'+qs(context);
  el('title').textContent=m.title;el('summary').textContent=[m.number,m.filed,m.inventors].filter(Boolean).join(' · ');
  el('tags').innerHTML=badges(m.tags);
  legacy=listing.items.find(f=>f.original);
  await render();
}
el('edit').onclick=()=>editForm('专利关键词',tagFields(drafts.member.tags),async form=>{
  await json('/api/reader/tags?'+qs(context),bodyOptions({tags:readTags(form),previous:drafts.member.tags},'PATCH'));await changed();
});
el('move').onclick=async()=>{
  try{
    const data=await json('/api/family');
    editForm('调整所属家族',[['family','目标家族编号',drafts.member.family,'text',true]],async form=>{
      await json(endpoint('move'),bodyOptions(form));await changed();
    });
    const options=node('datalist');options.id='availableFamilies';
    for(const f of data.families)options.append(new Option(f.name,f.number));
    el('fields').querySelector('input').setAttribute('list',options.id);el('fields').append(options);
  }catch(error){message(error);}
};
const updates=typeof BroadcastChannel==='function'?new BroadcastChannel('word-reader-'+scope+'-'+id):null;
async function changed(){
  updates?.postMessage('reload');
  await load();
}
if(updates)updates.onmessage=({data})=>{
  if(data?.wordBox){
    const {file,image,label}=data.wordBox;
    if(sameWord(wordView?.file,file))refreshBoxLabels(wordView,image,label).catch(message);
  }else load().catch(message);
};

const mode=params.get('mode');
const frame=el('companion');
const body=document.body;
function sideURL(display,section){
  const url=new URL(location.href);
  url.searchParams.set('mode',display);
  url.searchParams.set('tab',section);
  return url;
}
if(mode==='pane' || mode==='window'){
  body.classList.add(mode);
  frame.remove();
  el('divider').remove();
  el('layoutToggle').hidden=true;
  el('popout').hidden=true;
}else{
  const drawingURL=sideURL('pane','一年期定稿');
  drawingURL.searchParams.set('section','附图');
  frame.src=drawingURL;
  el('layoutToggle').onclick=()=>{
    const single=body.classList.toggle('single');
    el('layoutToggle').textContent=single?'双栏对照':'单栏阅读';
  };
  el('popout').onclick=()=>{
    const state=new URLSearchParams(frame.contentWindow.location.search);
    const url=sideURL('window',state.get('tab')||'一年期定稿');
    url.searchParams.set('section',state.get('section')||'附图');
    const popup=window.open(url,'dossier-'+scope+'-'+id,'popup,width=1100,height=900,resizable=yes');
    if(popup)popup.focus();
    else message(new Error('请允许此页面打开第二屏窗口。'));
  };
  const divider=el('divider'), workspace=el('workspace');
  function resize(percent){
    const width=Math.round(Math.min(75,Math.max(25,percent)));
    workspace.style.setProperty('--split',width+'%');
    divider.setAttribute('aria-valuenow',width);
  }
  divider.onpointerdown=event=>{
    divider.setPointerCapture(event.pointerId);
    workspace.classList.add('resizing');
  };
  divider.onpointermove=event=>{
    if(!divider.hasPointerCapture(event.pointerId))return;
    const rect=workspace.getBoundingClientRect();
    resize(100*(event.clientX-rect.left)/rect.width);
  };
  divider.onlostpointercapture=()=>workspace.classList.remove('resizing');
  divider.onkeydown=event=>{
    if(!['ArrowLeft','ArrowRight'].includes(event.key))return;
    event.preventDefault();resize(Number(divider.getAttribute('aria-valuenow'))+(event.key==='ArrowLeft'?-5:5));
  };
}
load().catch(message);
