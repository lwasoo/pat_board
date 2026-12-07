const archiveCategories=['前案','一年期定稿','公开版','授权版','审查','年费','其他资料'];
const archiveDialog=el('archiveDialog');
let archiveJobs=[];

function archiveOptions(select, label, options) {
  select.replaceChildren(new Option(label,''));
  for(const [value,text] of options)select.add(new Option(text,value));
}

function archiveMembers(select,label) {
  archiveOptions(select,label,family.members.map((member,index)=>[String(index),member.number+' · '+member.title]));
}

function archiveTypes(select,label) {
  archiveOptions(select,label,archiveCategories.map(type=>[type,type]));
}

function suggestArchive(file) {
  const name=file.name;
  const compact=numberKey(name);
  const dates=name.match(/20\d{6}/g)||[];
  function numberInFile(number){
    if(!number)return false;
    const escaped=numberKey(number).replace(/[.*+?^${}()|[\]\\]/g,'\\$&');
    return new RegExp('(?:^|[^A-Z0-9])'+escaped+'(?:$|[^A-Z0-9])').test(compact);
  }
  const named=family.members.filter(member=>[member.publication,member.number].some(numberInFile));
  const dated=family.members.filter(member=>member.filed?.replaceAll('-','')===dates.at(-1));
  const word=/\.docx?$/i.test(name);
  let role='', tentative='';
  if(word){
    const prior=/前案|原案|初稿|旧稿|priority[ _.-]?draft/i.test(name);
    const final=/一年期|定稿|正式稿|final[ _.-]?draft/i.test(name);
    if(prior!==final)role=prior?'前案':'一年期定稿';
    else if(!prior && dates.length)tentative=dates.length>=3?'一年期定稿':'前案';
  }else if(/\.pdf$/i.test(name)){
    const receipt=/缴费|年费|receipt/i.test(name);
    const office=/审查|restriction|election|office[._ -]?action|(?:^|[_. -])OA(?:[_. -]|$)/i.test(name);
    if(office!==receipt)role=office?'审查':'年费';
    else if(!office){
      const published=/公开版|(?:CN|US|EP|WO|IN)\s*\d+\s*A\d?(?![a-z0-9])/i.test(name);
      const granted=/授权版|授权文本|(?:CN|US|EP|IN)\s*\d+\s*[BU]\d?(?![a-z0-9])/i.test(name);
      if(published!==granted)role=published?'公开版':'授权版';
      else if(/通知/.test(name))tentative='审查';
    }
  }else if(/\.xlsx?$/i.test(name) && /缴费|年费|annuit/i.test(name))role='年费';
  const member=named.length===1?String(family.members.indexOf(named[0])):'';
  const candidates=named.length>1?named:(!named.length?dated:[]);
  const hint=[tentative?'建议目录 '+tentative:'',
    candidates.length?'候选专利 '+candidates.map(item=>item.number).join('、'):''].filter(Boolean).join(' · ');
  return {member,role,hint};
}

function refreshArchiveControls() {
  el('batchAssignments').hidden=!archiveJobs.length;
  el('archiveMember').disabled=familyFolders.has(el('archiveCategory').value);
  el('applyArchive').disabled=!archiveJobs.some(job=>job.selected.checked && !job.done);
  el('selectArchive').disabled=!archiveJobs.some(job=>!job.done);
  el('store').disabled=archiveJobs.every(job=>job.done || job.conflict);
}

function changeAssignment(job) {
  const shared=familyFolders.has(job.category.value);
  job.member.hidden=job.member.disabled=shared;
  job.row.classList.toggle('family-assignment',shared);
  job.conflict=false;
  job.status.textContent='';
  job.rename.hidden=true;
}

function addArchiveFile(file) {
  const suggested=suggestArchive(file);
  const row=familyElement('div','','assignment');
  const selected=familyElement('input');selected.type='checkbox';
  selected.setAttribute('aria-label','勾选 '+file.name);
  selected.onchange=refreshArchiveControls;
  const label=familyElement('span',file.name);
  const labelCell=familyElement('div','','archive-file');
  const remove=familyElement('button','移除');
  remove.setAttribute('aria-label','移除 '+file.name);
  remove.onclick=()=>{
    archiveJobs=archiveJobs.filter(job=>job.row!==row);
    row.remove();
    refreshArchiveControls();
  };
  labelCell.append(label,remove);
  const member=familyElement('select'),category=familyElement('select');
  member.setAttribute('aria-label',file.name+' 所属专利');
  category.setAttribute('aria-label',file.name+' 归档目录');
  archiveMembers(member,'选择专利');member.value=suggested.member;
  archiveTypes(category,'选择目录');category.value=suggested.role;
  const result=familyElement('div','','archive-result'),status=familyElement('span');
  const rename=familyElement('button','改名');
  const job={file,row,member,category,selected,status,rename,remove,name:file.name,done:false,conflict:false};
  category.onchange=member.onchange=()=>{changeAssignment(job);refreshArchiveControls();};
  rename.onclick=()=>{
    const value=prompt('以新文件名归档，请保留扩展名',job.name)?.trim();
    if(!value || value===job.name)return;
    job.name=value;label.textContent=value;
    changeAssignment(job);refreshArchiveControls();
  };
  changeAssignment(job);
  result.append(status,rename);
  row.append(selected,labelCell,member,category);
  if(suggested.hint)row.append(familyElement('small',suggested.hint,'archive-hint'));
  row.append(result);
  el('assignments').append(row);
  archiveJobs.push(job);
}

el('archive').onclick=()=>{
  archiveJobs=[];
  el('assignments').replaceChildren();
  el('archiveFamily').textContent='归档到家族 '+family.number+' · '+family.name;
  el('archiveStatus').textContent='';
  archiveTypes(el('archiveCategory'),'目录保持原选项');
  archiveMembers(el('archiveMember'),'所属专利保持原选项');
  refreshArchiveControls();
  archiveDialog.showModal();
};
el('chooseArchiveFiles').onclick=()=>el('batch').click();
el('dismiss').onclick=()=>archiveDialog.close();
archiveDialog.oncancel=event=>{if(el('dismiss').disabled)event.preventDefault();};
el('batch').onchange=event=>{
  const files=[...event.target.files];event.target.value='';
  for(const file of files)addArchiveFile(file);
  if(files.length)el('archiveStatus').textContent='已追加 '+files.length+' 份文件。';
  refreshArchiveControls();
};
el('archiveCategory').onchange=refreshArchiveControls;
el('selectArchive').onclick=()=>{
  const pending=archiveJobs.filter(job=>!job.done);
  const select=pending.some(job=>!job.selected.checked);
  for(const job of pending)job.selected.checked=select;
  refreshArchiveControls();
};
el('applyArchive').onclick=()=>{
  const category=el('archiveCategory').value,member=el('archiveMember').value;
  if(!category && !member)return;
  for(const job of archiveJobs.filter(job=>job.selected.checked && !job.done)){
    if(category)job.category.value=category;
    if(member && !familyFolders.has(job.category.value))job.member.value=member;
    changeAssignment(job);
  }
  refreshArchiveControls();
};
el('store').onclick=async()=>{
  const controls=[...archiveDialog.querySelectorAll('button,select,input')];
  controls.forEach(control=>control.disabled=true);
  el('archiveStatus').textContent='正在归档…';
  let written=0;
  try{
    for(const job of archiveJobs){
      if(job.done || job.conflict)continue;
      const path=job.category.value;
      const shared=familyFolders.has(path);
      if(!path || (!shared && job.member.value==='')){
        job.status.textContent=path?'待选所属专利':'待选目录';
        continue;
      }
      const member=family.members[Number(job.member.value)];
      const owner=shared?{family:family.number}:{id:member.id,scope:member.scope};
      try{
        await json(familyFilesURL(owner,path,{action:'upload',name:job.name}),{method:'POST',body:job.file});
        job.done=true;job.selected.checked=false;written++;
        job.status.textContent='已归档';
      }catch(error){
        job.conflict=error.status===409;
        job.status.textContent=job.conflict?'同名，已跳过':error.message;
        job.rename.hidden=!job.conflict;
      }
    }
    const saved=archiveJobs.filter(job=>job.done).length;
    el('archiveStatus').textContent='已归档 '+saved+' 份，未归档 '+(archiveJobs.length-saved)+' 份。';
    if(written)await (section==='members'?showFamilyInventory(family):renderFamilySection(family,section)).catch(message);
  }finally{
    controls.forEach(control=>control.disabled=false);
    for(const job of archiveJobs){
      job.selected.disabled=job.category.disabled=job.done;
      job.remove.hidden=job.done;
      job.member.disabled=job.done || job.member.hidden;
    }
    refreshArchiveControls();
  }
};
