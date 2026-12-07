const byId = id => document.getElementById(id);
const query = new URLSearchParams(location.search);
const sharedFamily = query.get('family');
let scope = sharedFamily ? 'family' : query.get('scope') === 'library' ? 'library' : 'ledger';
let id = sharedFamily || (/^[1-9]\d*$/.test(query.get('id')) ? query.get('id') : '');
let path = id ? query.get('path') || '' : '', generation = 0;
const ownerParams = ({id,scope}) => scope==='family' ? {family:id} : id ? {id,scope} : {};
const filesURL = (owner,params) => '/api/files?'+new URLSearchParams({...ownerParams(owner),...params});
const explorerURL = (owner,path) => '/files.html?'+new URLSearchParams({...ownerParams(owner),path});
async function request(params, options, owner={id,scope}) {
  const response = await fetch(filesURL(owner,{path,...params}),options), data = await response.json();
  if (!response.ok) throw new Error(data.error);
  return data;
}
function button(text, action) {
  const b=document.createElement('button'); b.textContent=text;
  b.onclick=async()=>{try{await action();}catch(e){byId('message').textContent=e.message;}};
  return b;
}
const roots = [];
const memberFamilies = new Map();
const familyRecord = (number) => roots.find(root=>root.id===number);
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
      for(const member of item.members)group.append(treeNode(member,'',member.number+' · '+member.title));
    }
  }
  return node;
}
async function drawTree() {
  const ticket=++treeVersion;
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
  await Promise.all(roots.map(item=>fill(item,'')));
  if(ticket===treeVersion)byId('tree').replaceChildren(...roots.map(item=>treeNode(item,'',item.number+' · '+item.title)));
}
function navigate(item,dir) {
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
  const family = scope==='family' ? familyRecord(id) : memberFamilies.get(key({id,scope},''));
  history.replaceState(null,'',id?explorerURL({id,scope},path):location.pathname);
  byId('return').href=scope==='family'?'/?'+new URLSearchParams({family:id}):id?'/reader.html?id='+id+(scope==='library'?'&library=1':''):'/';
  byId('return').textContent=scope==='family'?'返回家族':id?'返回专利阅读':'返回家族首页';
  byId('fee').hidden=!family;
  byId('fee').href=family?'/?'+new URLSearchParams({family:family.id,tab:'fees'}):'/';
  byId('mkdir').hidden=!id || scope==='family';
  byId('upload').hidden=!canUpload({id,scope,path});
  byId('removeFolder').hidden=!id || !path || scope==='family';
  byId('search').value='';
  byId('search').placeholder=id?'搜索本目录及子目录':'搜索专利、标签、文件夹或文件名';
  if(!id){byId('title').textContent='全部家族文件';byId('number').textContent='';byId('crumb').replaceChildren();}
  return Promise.all([drawTree(),id?load():loadCatalog()]);
}
function go(next){return navigate({id,scope},next);}
async function removeEntry(item) {
  if(!confirm('删除「'+item.name+'」'+(item.folder?'及其中所有内容':item.original?'及其本地 PDF 识别结果':'')+'？'))return;
  const owner={id,scope};
  const result=await request(item.original?{action:'original',path:'',version:item.version}:{path:item.path},{method:'DELETE'});
  children.clear();
  if(id!==owner.id || scope!==owner.scope)return drawTree();
  if(path && !(result.path===path || result.path.startsWith(path+'/')))return go(result.path);
  return Promise.all([load(),drawTree()]);
}
async function load() {
  const version=++generation, q=byId('search').value.trim();
  try {
    const data=await request({q});
    if(version!==generation)return;
    const family = scope==='family' ? familyRecord(id) : memberFamilies.get(key({id,scope},''));
    byId('title').textContent=scope==='family'?family.title:data.title;
    byId('number').textContent=family?'家族 '+family.number:'';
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
      if(!item.folder || scope!=='family')row.append(button('删除',()=>removeEntry(item)));
      list.append(row);
    }
  } catch(e){if(version===generation)byId('message').textContent=e.message;}
}
async function loadCatalog() {
  const version = ++generation;
  try {
    const q=byId('search').value.trim();
    const data=q?await request({action:'catalog',q}):{items:roots.map(root=>({...root,family:root.id,path:''}))};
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
      if(!item.folder && /\.(pdf|png|jpe?g|txt)$/i.test(item.path)){
        const preview=document.createElement('a');preview.textContent='预览';preview.target='_blank';preview.rel='noopener';
        preview.href=filesURL(owner,{action:'preview',path:item.path});
        row.append(preview);
      }
      list.append(row);
    }
  } catch(e){if(version===generation)byId('message').textContent=e.message;}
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
byId('search').oninput=()=>id?load():loadCatalog();
async function initialize(){
  const {families}=await request({action:'catalog',path:''},undefined,{});
  for(const family of families){
    const item={id:family.number,scope:'family',number:family.number,title:family.name,members:family.members};
    roots.push(item);
    for(const member of family.members)memberFamilies.set(key(member,''),item);
  }
  const owner=scope==='family'?familyRecord(id):id?{id,scope}:null;
  await navigate(owner,owner?path:'');
}
initialize().catch(report);
