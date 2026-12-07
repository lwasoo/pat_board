const byId = id => document.getElementById(id);
const query = new URLSearchParams(location.search);
const sharedFamily = query.get('family');
let scope = sharedFamily ? 'family' : query.get('scope') === 'library' ? 'library' : 'ledger';
let id = sharedFamily || (/^[1-9]\d*$/.test(query.get('id')) ? query.get('id') : '');
let searchTimer, currentRequest;
let path = id ? query.get('path') || '' : '', generation = 0;
const ownerParams = ({id,scope}) => scope==='family' ? {family:id} : id ? {id,scope} : {};
const filesURL = (owner,params) => '/api/files?'+new URLSearchParams({...ownerParams(owner),...params});
const explorerURL = (owner,path,file='') => '/files.html?'+new URLSearchParams({...ownerParams(owner),path,...(file?{file}:{})});
async function request(params, options, owner={id,scope}) {
  const response = await appFetch(filesURL(owner,{path,...params}),options), data = await response.json();
  if (!response.ok) throw new Error(data.error);
  return data;
}
function button(text, action) {
  const b=document.createElement('button'); b.textContent=text;
  b.onclick=async()=>{try{await action();}catch(e){byId('message').textContent=e.message;}};
  return b;
}
const standardFolders=new Set(['一年期定稿','前案','审查','其他资料','公开版','授权版','年费']);
const roots = [];
const memberFamilies = new Map();
const familyRecord = (number) => roots.find(root=>root.id===number);
const currentFamily = () => scope==='family' ? familyRecord(id) : memberFamilies.get(key({id,scope},''));
const isSharedRoot = () => scope==='family' && !path;
const canUpload = (owner) => owner.id && (owner.scope!=='family' || owner.path);
const children = new Map(), expanded = new Set();
let treeVersion = 0;
const key = (item, dir) => JSON.stringify([item.scope,String(item.id),dir]);
function treeNode(item, dir, label) {
  const node = document.createElement('li'), line=document.createElement('div');
  const nodeKey = key(item,dir), open=expanded.has(nodeKey);
  const toggle = button(open?'▾':'▸', async()=>{
    if(open) expanded.delete(nodeKey);
    else expanded.add(nodeKey);
    await drawTree();
  });
  toggle.className='disclosure';
  toggle.setAttribute('aria-label',(open?'折叠 ':'展开 ')+label);
  toggle.setAttribute('aria-expanded',String(open));
  const select = button(label,()=>navigate(item,dir));
  select.className='folder-name';
  select.title=dir || item.title;
  dropTarget(line,()=>({id:item.id,scope:item.scope,path:dir}));
  if(String(item.id)===id && item.scope===scope && path===dir)select.setAttribute('aria-current','location');
  line.append(toggle,select);node.append(line);
  if(open) {
    const group=document.createElement('ul');node.append(group);
    const pending=children.get(nodeKey);
    if(pending) for(const sub of pending)group.append(treeNode(item,sub.path,sub.name));
    if(item.scope==='family' && !dir){
      if(item.members.length){
        const heading=document.createElement('li');heading.className='tree-group';heading.textContent='成员专利';
        group.append(heading);
      }
      for(const member of item.members)group.append(treeNode(member,'',member.number+' · '+member.title));
    }
  }
  return node;
}
async function drawTree() {
  const ticket=++treeVersion;
  const family=currentFamily();
  const visible=family?[family]:roots;
  // Fetch only visible, expanded directories, including ancestors of a deep link.
  async function fill(item,dir) {
    const k=key(item,dir);
    if(!expanded.has(k))return;
    if(!children.has(k)){
      const data=await request({path:dir},undefined,item);
      if(ticket!==treeVersion)return;
      children.set(k,data.items.filter(entry=>entry.folder));
    }
    const branches=children.get(k).map(sub=>fill(item,sub.path));
    if(item.scope==='family' && !dir)branches.push(...item.members.map(member=>fill(member,'')));
    await Promise.all(branches);
  }
  await Promise.all(visible.map(item=>fill(item,'')));
  if(ticket===treeVersion)byId('tree').replaceChildren(...visible.map(item=>treeNode(item,'',item.number+' · '+item.title)));
}
function cancelSearch() {
  clearTimeout(searchTimer);
  currentRequest?.abort();
  generation++;
}
function browseRequest(params, owner) {
  currentRequest?.abort();
  currentRequest = new AbortController();
  return request(params, {signal:currentRequest.signal}, owner);
}
function navigate(item,dir,file='') {
  cancelSearch();
  byId('legacyFolder').hidden=true;
  id=item?String(item.id):'';scope=item?.scope || 'ledger';path=dir;
  if(item) {
    expanded.add(key(item,''));
    const family=memberFamilies.get(key(item,''));
    if(family)expanded.add(key(family,''));
    let ancestor='';
    for(const name of dir.split('/').filter(Boolean)){
      ancestor=ancestor?ancestor+'/'+name:name;
      expanded.add(key(item,ancestor));
    }
  }
  byId('items').replaceChildren();
  byId('crumb').replaceChildren();
  closePreview();
  const family=currentFamily();
  const familyTab=({'公开版':'published','授权版':'granted','年费':'fees'})[path.split('/')[0]]||'members';
  history.replaceState(null,'',id?explorerURL({id,scope},path,file):location.pathname);
  byId('return').href=scope==='family'?'/?'+new URLSearchParams({family:id,tab:familyTab}):id?'/reader.html?id='+id+(scope==='library'?'&library=1':''):'/';
  byId('return').textContent=scope==='family'?'返回家族':id?'返回专利阅读':'返回家族首页';
  byId('fee').hidden=!family;
  byId('fee').href=family?'/?'+new URLSearchParams({family:family.id,tab:'fees'}):'/';
  byId('mkdir').hidden=!id || isSharedRoot();
  byId('upload').hidden=!canUpload({id,scope,path});
  byId('removeFolder').hidden=!id || !path || standardFolders.has(path);
  byId('search').value='';
  byId('search').placeholder=id?'搜索本目录及子目录':'搜索专利、标签、文件夹或文件名';
  if(!id){byId('title').textContent='全部家族文件';byId('number').textContent='';byId('crumb').replaceChildren();}
  return Promise.all([drawTree(),id?load(file):loadCatalog()]);
}
function go(next){return navigate({id,scope},next);}
async function removeEntry(item) {
  if(!confirm('删除「'+item.name+'」'+(item.folder?'及其中所有内容':item.original?'及其本地 PDF 识别结果':'')+'？'))return;
  const owner={id,scope};
  const result=await request(item.original?{action:'original',path:'',version:item.version}:{path:item.path},{method:'DELETE'});
  children.clear();
  if(id!==owner.id || scope!==owner.scope)return drawTree();
  closePreview();
  history.replaceState(null,'',explorerURL({id,scope},path));
  if(path && !(result.path===path || result.path.startsWith(path+'/')))return go(result.path);
  return Promise.all([load(),drawTree()]);
}
async function load(file='') {
  const version=++generation, q=byId('search').value.trim();
  if(isSharedRoot() && q)return loadCatalog(currentFamily());
  try {
    const data=await browseRequest({q});
    if(version!==generation)return;
    const family=currentFamily();
    byId('title').textContent=scope==='family'?family.title:data.title;
    byId('number').textContent=family?'家族 '+family.number:'';
    const legacy=byId('legacyFolder');
    legacy.hidden=!data.legacyFolder;
    legacy.textContent=data.legacyFolder?
      '发现归属待确认的旧目录。原文件保留在 data/documents/'+data.legacyFolder+'，请核对归属后上传到各自目录。':'';
    const crumbs=byId('crumb');
    crumbs.replaceChildren(button(scope==='family'?family.title:data.title,()=>go('')));
    if(family && scope!=='family')crumbs.prepend(button(family.title,()=>navigate(family,'')),' / ');
    let current='';
    for(const part of path.split('/').filter(Boolean)) {
      current=current?current+'/'+part:part;
      const dest=current;crumbs.append(' / ',button(part,()=>go(dest)));
    }
    const items=isSharedRoot()?[
      ...data.items,
      ...family.members.map(member=>({name:member.number+' · '+member.title,member,folder:true,path:''}))
    ].filter(item=>item.name.toLowerCase().includes(q.toLowerCase())):data.items;
    byId('message').textContent=items.length?'':q?'没有找到匹配项':'这个文件夹是空的';
    const list=byId('items');list.replaceChildren();
    for(const item of items) {
      const row=document.createElement('div');row.className='file-row';
      const label=q&&item.path?item.path:item.name;
      let entry;
      if(item.folder) entry=button('📁 '+label,()=>item.member?navigate(item.member,''):go(item.path));
      else {
        entry=document.createElement('a');entry.textContent=label;
        entry.href=item.original?(scope==='library'?'/api/reader':'/api/patents')+'/document/file?id='+encodeURIComponent(id):filesURL({id,scope},{action:'download',path:item.path});
        entry.download=item.name;
      }
      entry.className='entry';row.append(entry);
      const meta=document.createElement('small');meta.textContent=item.original?'专利原文':item.folder?'文件夹':Math.ceil(item.size/1024)+' KB';row.append(meta);
      if(previewable(item))row.append(button('预览',()=>showPreview(item)));
      if(!item.standard && !item.member){
        if(!item.original && !standardFolders.has(item.path)){
          row.append(button('重命名',()=>editArchiveEntry(item,false)));
          row.append(button('移动到',()=>editArchiveEntry(item,true)));
        }
        row.append(button('删除',()=>removeEntry(item)));
      }
      list.append(row);
    }
    const selected=items.find(item=>item.path===file && previewable(item));
    if(selected)await showPreview(selected);
  } catch(e){if(version===generation)byId('message').textContent=e.message;}
}
async function loadCatalog(within) {
  const version = ++generation;
  try {
    const q=byId('search').value.trim();
    const data=q?await browseRequest({action:'catalog',q,...(within?{within:within.id}:{})},{})
      :{items:roots.map(root=>({...root,family:root.id,path:''}))};
    if(version!==generation)return;
    const list=byId('items');list.replaceChildren();
    byId('message').textContent=data.items.length?'':'没有找到匹配项';
    for(const item of data.items) {
      const row=document.createElement('div');row.className='file-row';
      const link=document.createElement('a');link.className='entry';link.textContent=item.path||item.title;
      const owner=item.family!=null?familyRecord(item.family):item;
      if(!owner)continue;
      const directory=item.folder?item.path:item.path.split('/').slice(0,-1).join('/');
      link.href=explorerURL(owner,directory);
      link.onclick=e=>{
        if(e.ctrlKey || e.metaKey)return;
        e.preventDefault();
        navigate(owner,directory).catch(report);
      };
      const family=owner.scope==='family'?owner:memberFamilies.get(key(owner,''));
      const meta=document.createElement('small');meta.textContent=family?'家族 '+family.number:item.number;
      row.append(link,meta);
      if(previewable(item)){
        const preview=document.createElement('a');preview.textContent='预览';
        preview.href=explorerURL(owner,directory,item.path);
        preview.onclick=e=>{
          if(e.ctrlKey || e.metaKey)return;
          e.preventDefault();navigate(owner,directory,item.path).catch(report);
        };
        row.append(preview);
      }
      list.append(row);
    }
  } catch(e){if(version===generation)byId('message').textContent=e.message;}
}
const previewable=item=>!item.folder && (item.original || /\.(pdf|png|jpe?g|txt|docx?|xlsx)$/i.test(item.path));
let previewVersion=0;
function closePreview(){
  previewVersion++;
  byId('filePreview').hidden=true;
  byId('filePreview').replaceChildren();
}
async function showPreview(item){
  const version=++previewVersion;
  const owner={id,scope};
  const target=byId('filePreview');
  const title=document.createElement('h2');title.textContent=item.name;
  const close=button('关闭预览',()=>{
    closePreview();history.replaceState(null,'',explorerURL(owner,path));
  });
  target.hidden=false;target.replaceChildren(title,close);
  history.replaceState(null,'',explorerURL(owner,path,item.path));
  const address=new URLSearchParams({...ownerParams(owner),path:item.path});
  if(item.original || /\.(pdf|png|jpe?g|txt)$/i.test(item.path)){
    const iframe=document.createElement('iframe');iframe.title=item.name;
    iframe.src=item.original?(scope==='library'?'/api/reader':'/api/patents')+'/document/file?id='+id
      :filesURL(owner,{action:'preview',path:item.path});
    target.append(iframe);
  }else{
    const sheet=/\.xlsx$/i.test(item.path);
    address.set('action',sheet?'sheet':'word');
    const response=await appFetch('/api/family?'+address);
    const data=await response.json();
    if(version!==previewVersion)return;
    if(!response.ok)throw new Error(data.error);
    if(sheet){
      for(const [name,rows] of Object.entries(data.sheets)){
        const details=document.createElement('details');details.open=!target.querySelector('details');
        const summary=document.createElement('summary');summary.textContent=name;
        const scroll=document.createElement('div');scroll.className='file-preview-table';
        const table=document.createElement('table');
        for(const values of rows){
          const row=table.insertRow();
          for(const value of values)row.insertCell().textContent=value??'';
        }
        scroll.append(table);details.append(summary,scroll);target.append(details);
      }
    }else{
      const text=document.createElement('div');text.className='file-preview-text';
      for(const paragraph of data.paragraphs){
        const line=document.createElement('p');line.textContent=paragraph;text.append(line);
      }
      target.append(text);
    }
  }
  target.scrollIntoView({block:'nearest'});
}
function report(error){byId('message').textContent=error.message;}
byId('allPatents').onclick=()=>navigate(null,'').catch(report);
byId('removeFolder').onclick=()=>removeEntry({name:path.split('/').pop(),folder:true,path}).catch(report);
byId('mkdir').onclick=async()=>{
  const name=prompt('新文件夹名称');
  if(!name)return;
  const owner={id,scope}, dir=path;
  try {
    await request({action:'mkdir',name},{method:'POST'});
    children.delete(key(owner,dir));
    if(id===owner.id && scope===owner.scope && path===dir)await navigate(owner,dir?dir+'/'+name:name);
    else await drawTree();
  } catch(error){report(error);}
};
async function uploadFiles(files,destination) {
  if(!canUpload(destination) || !files.length)return;
  const failures=[];
  for(const file of files){
    try{await request({action:'upload',path:destination.path,name:file.name},{method:'POST',body:file},destination);}
    catch(error){failures.push(file.name+'：'+error.message);}
  }
  children.clear();
  await Promise.all([drawTree(),id?load():loadCatalog()]);
  byId('message').textContent='已上传 '+(files.length-failures.length)+' 份。'+failures.join(' · ');
}
function dropTarget(element,destination) {
  element.ondragover=event=>{
    if(!event.dataTransfer.types.includes('Files') || !canUpload(destination()))return;
    event.preventDefault();element.classList.add('drop-target');
  };
  element.ondragleave=()=>element.classList.remove('drop-target');
  element.ondrop=event=>{
    event.preventDefault();element.classList.remove('drop-target');
    uploadFiles([...event.dataTransfer.files],destination()).catch(report);
  };
}
dropTarget(document.querySelector('.file-content'),()=>({id,scope,path}));
byId('upload').onclick=()=>byId('picker').click();
byId('picker').onchange=e=>{
  const files=[...e.target.files];e.target.value='';
  uploadFiles(files,{id,scope,path}).catch(report);
};
byId('search').oninput=()=>{
  closePreview();
  cancelSearch();
  searchTimer=setTimeout(()=>id?load():loadCatalog(),250);
};
async function initialize(){
  const {families}=await request({action:'catalog',path:''},undefined,{});
  for(const family of families){
    const item={id:family.number,scope:'family',number:family.number,title:family.name,members:family.members};
    roots.push(item);
    for(const member of family.members)memberFamilies.set(key(member,''),item);
  }
  const owner=scope==='family'?familyRecord(id):id?{id,scope}:null;
  await navigate(owner,owner?path:'',query.get('file')||'');
}
initialize().catch(report);
