const byId = id => document.getElementById(id);
const query = new URLSearchParams(location.search);
let id = /^[1-9]\d*$/.test(query.get('id')) ? query.get('id') : '', scope = query.get('scope') || 'ledger';
let path = id ? query.get('path') || '' : '', generation = 0;
function url(params={}) {
  return '/api/files?'+new URLSearchParams({...(id ? {id,scope} : {}),path,...params});
}
async function request(params, options) {
  const response = await fetch(url(params),options), data = await response.json();
  if (!response.ok) throw new Error(data.error);
  return data;
}
function button(text, action) {
  const b=document.createElement('button'); b.textContent=text;
  b.onclick=async()=>{try{await action();}catch(e){byId('message').textContent=e.message;}};
  return b;
}
const roots = [];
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
      const data=await request({id:item.id,scope:item.scope,path:dir});
      if(ticket!==treeVersion)return;
      children.set(k,data.items.filter(entry=>entry.folder));
    }
    await Promise.all(children.get(k).map(sub=>fill(item,sub.path)));
  }
  await Promise.all(roots.map(item=>fill(item,'')));
  if(ticket===treeVersion)byId('tree').replaceChildren(...roots.map(item=>treeNode(item,'',item.number)));
}
function navigate(item,dir) {
  id=item?String(item.id):'';scope=item?.scope || 'ledger';path=dir;
  if(item) {
    expanded.add(key(item,''));
    let ancestor='';
    for(const name of dir.split('/').filter(Boolean)){
      ancestor=ancestor?ancestor+'/'+name:name;
      expanded.add(key(item,ancestor));
    }
  }
  byId('items').replaceChildren();
  byId('crumb').replaceChildren();
  const params=new URLSearchParams({id,scope,path});
  history.replaceState(null,'',id?'?'+params:location.pathname);
  byId('return').href=id?'/reader.html?id='+id+(scope==='library'?'&library=1':''):'/';
  byId('return').textContent=id?'返回专利阅读':'返回文献库';
  for(const name of ['fee','mkdir','upload'])byId(name).hidden=!id;
  byId('removeFolder').hidden=!id || !path;
  byId('search').value='';
  byId('search').placeholder=id?'搜索本目录及子目录':'搜索专利、标签、文件夹或文件名';
  if(!id){byId('title').textContent='全部专利文件';byId('number').textContent='';byId('crumb').replaceChildren();}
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
    byId('title').textContent=data.title; byId('number').textContent='data/documents/'+data.folder;
    const crumbs=byId('crumb'); crumbs.replaceChildren(button(data.folder,()=>go('')));
    let current='';
    for(const part of path.split('/').filter(Boolean)) {
      current=current?current+'/'+part:part;
      const dest=current;crumbs.append(' / ',button(part,()=>go(dest)));
    }
    byId('message').textContent=data.items.length?'':q?'没有找到匹配项':'这个文件夹是空的';
    const list=byId('items');list.replaceChildren();
    for(const item of data.items) {
      const row=document.createElement('div');row.className='file-row';
      const label=q&&item.path?item.path:item.name;
      let entry;
      if(item.folder) entry=button('📁 '+label,()=>go(item.path));
      else {
        entry=document.createElement('a');entry.textContent=label;
        entry.href=item.original?(scope==='library'?'/api/reader':'/api/patents')+'/document/file?id='+encodeURIComponent(id):url({action:'download',path:item.path});
        entry.download=item.name;
      }
      entry.className='entry';row.append(entry);
      const meta=document.createElement('small');meta.textContent=item.original?'专利原文':item.folder?'文件夹':Math.ceil(item.size/1024)+' KB';row.append(meta);
      row.append(button('删除',()=>removeEntry(item)));
      list.append(row);
    }
  } catch(e){if(version===generation)byId('message').textContent=e.message;}
}
async function loadCatalog() {
  const version = ++generation;
  try {
    const data = await request({action:'catalog', q:byId('search').value.trim()});
    if(version!==generation)return;
    const list=byId('items');list.replaceChildren();
    byId('message').textContent=data.items.length?'':'没有找到匹配项';
    for(const item of data.items) {
      const row=document.createElement('div');row.className='file-row';
      const link=document.createElement('a');link.className='entry';link.textContent=item.path||item.title;
      const directory=item.folder?item.path:item.path.split('/').slice(0,-1).join('/');
      link.href='/files.html?'+new URLSearchParams({id:item.id,scope:item.scope,path:directory});
      link.onclick=e=>{if(e.ctrlKey || e.metaKey)return;e.preventDefault();navigate(item,directory).catch(report);};
      const meta=document.createElement('small');meta.textContent=item.number;
      row.append(link,meta);list.append(row);
    }
  } catch(e){if(version===generation)byId('message').textContent=e.message;}
}
function report(error){byId('message').textContent=error.message;}
byId('allPatents').onclick=()=>navigate(null,'').catch(report);
byId('removeFolder').onclick=()=>removeEntry({name:path.split('/').pop(),folder:true,path}).catch(report);
byId('fee').onclick=()=>go('年费').catch(report);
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
  if(!destination.id || !files.length)return;
  let failed;
  try {
    for(const file of files)await request({action:'upload',...destination,name:file.name},{method:'POST',body:file});
  } catch(error){failed=error;}
  children.delete(key(destination,''));
  await Promise.all([drawTree(),id?load():loadCatalog()]);
  if(failed)report(failed);
}
function dropTarget(element,destination) {
  element.ondragover=event=>{
    if(!event.dataTransfer.types.includes('Files') || !destination().id)return;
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
  roots.push(...(await request({action:'catalog'})).items);
  await navigate(id?{id,scope}:null,path);
}
initialize().catch(report);
