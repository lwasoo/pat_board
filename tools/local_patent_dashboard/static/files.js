const byId = id => document.getElementById(id);
const query = new URLSearchParams(location.search);
const id = query.get('id'), scope = query.get('scope') || 'ledger';
const reader = '/reader.html?id='+encodeURIComponent(id)+(scope==='library'?'&library=1':'');
let path = query.get('path') || '', generation = 0;
byId('return').href = reader;
function url(params={}) { return '/api/files?'+new URLSearchParams({id,scope,path,...params}); }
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
function go(next) { path=next; byId('search').value=''; return load(); }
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
      row.append(button('删除',async()=>{
        if(!confirm('删除「'+item.name+'」'+(item.folder?'及其中所有内容':item.original?'及其本地 PDF 识别结果':'')+'？'))return;
        const result=await request(item.original?{action:'original',path:'',version:item.version}:{path:item.path},{method:'DELETE'});
        if(path && !(result.path===path || result.path.startsWith(path+'/')))path=result.path;
        await load();
      }));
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
      const meta=document.createElement('small');meta.textContent=item.number;
      row.append(link,meta);list.append(row);
    }
  } catch(e){if(version===generation)byId('message').textContent=e.message;}
}
byId('fee').onclick=()=>go('年费');
byId('mkdir').onclick=async()=>{const name=prompt('新文件夹名称');if(!name)return;try{await request({action:'mkdir',name},{method:'POST'});await go(path);}catch(e){byId('message').textContent=e.message;}};
byId('upload').onclick=()=>byId('picker').click();
byId('picker').onchange=async e=>{
  const files=Array.from(e.target.files);e.target.value='';
  const destination=path;
  try{for(const file of files)await request({action:'upload',path:destination,name:file.name},{method:'POST',body:file});await load();}
  catch(error){await load();byId('message').textContent=error.message;}
};
if(id){
  byId('search').oninput=load;
  load();
} else {
  for(const name of ['fee','mkdir','upload'])byId(name).hidden=true;
  byId('search').placeholder='搜索专利、文件夹或文件名';
  byId('return').href='/';byId('return').textContent='返回文献库';
  byId('search').oninput=loadCatalog;loadCatalog();
}
