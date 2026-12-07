const relocationDialog=byId('relocation');
const relocationName=byId('relocationName');
const relocationOwner=byId('relocationOwner');
const relocationFolders=byId('relocationFolders');
const relocationUp=byId('relocationUp');
const relocationSave=byId('relocationSave');
const relocationCancel=byId('relocationCancel');
const relocationError=byId('relocationError');

function parentFolder(relative){
  return relative.includes('/')?relative.slice(0,relative.lastIndexOf('/')):'';
}

function editArchiveEntry(item, move){
  const source={id,scope};
  const family=currentFamily();
  const hasFamily=family && family.scope==='family';
  const choices=hasFamily?[family,...family.members]:[source];
  const current=choices.findIndex(owner=>key(owner,'')===key(source,''));
  if(current<0)choices.unshift(source);
  const getOwner=()=>choices[Number(relocationOwner.value)];
  let directory=parentFolder(item.path), ticket=0, saving=false;
  byId('relocationTitle').textContent=move?'移动文件或文件夹':'重命名';
  byId('relocationSource').textContent=item.path;
  byId('relocationLocation').hidden=!move;
  relocationName.value=item.name;
  relocationError.textContent='';
  relocationSave.textContent=move?'移动到此目录':'保存名称';
  relocationOwner.replaceChildren(...choices.map((owner,i)=>new Option(
    owner.scope==='family'?'家族共享 · '+owner.number:owner.number+' · '+owner.title,String(i)
  )));
  relocationOwner.value=String(Math.max(0,current));

  async function showFolders(){
    const requestId=++ticket;
    const owner=getOwner();
    relocationError.textContent='';
    byId('relocationPath').textContent='目标目录 · '+(directory||'根目录');
    relocationUp.disabled=!directory;
    relocationSave.disabled=true;
    relocationFolders.replaceChildren(new Option('选择子目录',''));
    try{
      const {items}=await request({path:directory},undefined,owner);
      if(requestId!==ticket || !relocationDialog.open)return;
      const sameOwner=key(owner,'')===key(source,'');
      for(const entry of items){
        if(!entry.folder || (sameOwner && (entry.path===item.path || entry.path.startsWith(item.path+'/'))))continue;
        relocationFolders.add(new Option(entry.name,entry.path));
      }
      relocationSave.disabled=owner.scope==='family' && !directory;
    }catch(error){
      if(requestId===ticket)relocationError.textContent=error.message;
    }
  }
  relocationOwner.onchange=()=>{directory='';showFolders();};
  relocationFolders.onchange=()=>{
    if(!relocationFolders.value)return;
    directory=relocationFolders.value;showFolders();
  };
  relocationUp.onclick=()=>{directory=parentFolder(directory);showFolders();};
  relocationCancel.onclick=()=>relocationDialog.close();
  relocationDialog.oncancel=event=>{if(saving)event.preventDefault();};
  byId('relocationForm').onsubmit=async event=>{
    event.preventDefault();
    if(relocationSave.disabled)return;
    const owner=move?getOwner():source;
    const name=relocationName.value.trim();
    if(!name){relocationError.textContent='请填写名称。';return;}
    const target={scope:owner.scope,id:owner.scope==='family'?String(owner.id):Number(owner.id)};
    const controls=[relocationName,relocationOwner,relocationFolders,relocationUp,relocationCancel,relocationSave];
    const disabled=controls.map(control=>control.disabled);
    for(const control of controls)control.disabled=true;
    saving=true;
    try{
      const result=await request({action:'relocate',path:item.path},{
        method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({owner:target,directory:move?directory:parentFolder(item.path),name})
      },source);
      relocationDialog.close();
      children.clear();
      await navigate(owner,parentFolder(result.path));
      byId('message').textContent=move?'已移动到 '+result.path:'已重命名为 '+name;
    }catch(error){relocationError.textContent=error.message;}
    finally{
      saving=false;
      controls.forEach((control,index)=>control.disabled=disabled[index]);
    }
  };
  relocationSave.disabled=false;
  relocationDialog.showModal();
  relocationName.select();
  if(move)showFolders();
}
