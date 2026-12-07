let families=[], family;
const selected=params.get('family');
const section=familyTabs.has(params.get('tab'))?params.get('tab'):'members';
function render(){
  const term=el('search').value.trim().toLowerCase();
  const display=family?family.members:families;
  const headers=family?['专利名称','申请号 / 公开号','申请日','发明人','状态','标签']:['家族编号','简要名称','最早申请日','发明人','成员数','标签'];
  el('head').innerHTML='<tr>'+headers.map(t=>'<th>'+t+'</th>').join('')+'</tr>';
  const rows=display.filter(r=>[r.number,r.name,r.title,r.publication,r.inventors,r.tags,...(r.members||[]).map(m=>[m.title,m.number,m.publication,m.tags].join(' '))].join(' ').toLowerCase().includes(term));
  el('rows').innerHTML=rows.map(r=>{
    const href=family?'/reader.html?'+qs({id:r.id,library:Number(r.scope==='library')}):'/?'+qs({family:r.number});
    const link=t=>'<a href="'+escapeText(href)+'">'+escapeText(t)+'</a>';
    const cells=family?[link(r.title),escapeText([r.number,r.publication].filter(Boolean).join(' / '))]:[link(r.number),link(r.name)];
    cells.push(escapeText(r.filed||'—'),escapeText(r.inventors||'—'),family?escapeText(r.status||'—'):r.members.length,badges(r.tags));
    return '<tr>'+cells.map(c=>'<td>'+c+'</td>').join('')+'</tr>';
  }).join('') || '<tr><td colspan="6">暂无匹配记录</td></tr>';
}
async function load(){
  families=(await json('/api/family')).families;family=families.find(f=>f.number===selected);
  el('back').hidden=!family;el('archive').hidden=!family;el('edit').hidden=!family;el('add').textContent=family?'添加专利':'新建家族';
  el('title').textContent=family?family.name:'专利家族';
  el('fileManager').href=family?'/files.html?'+qs({family:family.number}):'/files.html';
  el('summary').textContent=family?'家族 '+family.number+' · '+family.members.length+' 项专利':families.length+' 个家族';
  el('familyTags').innerHTML=badges(family?.tags);
  el('familyTabs').hidden=!family;
  const showMembers=!family || section==='members';
  el('memberList').hidden=!showMembers;
  el('familyInventory').hidden=!family || !showMembers;
  el('familyContent').hidden=showMembers;
  el('add').hidden=!showMembers;
  if(family)renderFamilyTabs(family.number,section);
  if(showMembers){
    render();
    if(family)await showFamilyInventory(family);
  }
  else await renderFamilySection(family,section);
}
function profile(f){
  editForm(f?'编辑家族':'新建家族',[['number','家族编号',f?.number,'text',true],['name','简要名称',f?.name,'text',true],['filed','申请日',f?.filed,'date'],['inventors','发明人',f?.inventors],...tagFields(f?.tags)],async data=>{
    const {number}=await json('/api/family?action=profile',bodyOptions({...data,previousNumber:f?.number,create:!f,tags:readTags(data)}));
    location.href=familyURL(number,section);
  });
}
el('edit').onclick=()=>profile(family);
el('add').onclick=()=>{
  if(!family)return profile(null);
  editForm('添加家族专利',[['applicationNumber','申请号','','text',true],['title','专利名称','','text',true],['publicationNumber','公开号'],['applicationDate','申请日','','date'],['inventors','发明人',family.inventors]],async data=>{
    await json('/api/family?action=member',bodyOptions({...data,familyNumber:family.number,familyName:family.name}));await load();
  });
};
bindExcelImport(el('excel'),el('sheet'),load,summary=>{el('msg').textContent=summary;});
el('exit').onclick=async()=>{if(confirm('退出本机看板？')){await json('/api/shutdown',{method:'POST'});el('msg').textContent='已退出';}};
el('search').oninput=render;load().catch(message);

function openArchive(){
  el('archiveFamily').textContent='归档到家族 '+family.number+' · '+family.name;
  el('archiveStatus').textContent='';
  if(!el('archiveDialog').open)el('archiveDialog').showModal();
}
el('archive').onclick=()=>{
  el('assignments').replaceChildren();
  el('store').disabled=true;
  openArchive();
};
el('chooseArchiveFiles').onclick=()=>el('batch').click();
el('dismiss').onclick=()=>el('archiveDialog').close();
el('archiveDialog').oncancel=event=>{
  if(el('dismiss').disabled)event.preventDefault();
};
el('batch').onchange=event=>{
  const chosen=[...event.target.files];event.target.value='';if(!chosen.length)return;
  const assignments=el('assignments');assignments.replaceChildren();
  const jobs=chosen.map(file=>{
    const name=file.name, upper=name.toUpperCase();
    const dates=name.match(/20\d{6}/g)||[];
    const named=family.members.filter(m=>(m.publication && upper.includes(m.publication.toUpperCase())) ||
      (m.number && upper.includes(m.number.toUpperCase())));
    const isWord=/\.(doc|docx)$/i.test(name);
    const dated=family.members.filter(m=>dates.length && m.filed?.replaceAll('-','')===dates.at(-1));
    let matches=named.length?named:dated;
    if(!named.length && isWord && dated.length>1){
      const normalize=text=>text.replace(/^AN? /i,'').toUpperCase();
      const title=normalize(name.replace(/^.*?-\d{8}(?:-\d{8})*-\d+-/,'').replace(/\.docx?$/i,''));
      const byTitle=dated.filter(m=>normalize(m.title)===title);
      const byLanguage=dated.filter(m=>m.region===(/[㐀-鿿]/.test(title)?'中国':'美国'));
      if(byTitle.length===1)matches=byTitle;
      else if(byLanguage.length===1)matches=byLanguage;
    }
    let role='';
    if(isWord){
      const prior=/前案|原案|初稿|旧稿|priority[ _.-]?draft/i.test(name);
      const final=/一年期|定稿|正式稿|final[ _.-]?draft/i.test(name);
      if(prior!==final)role=prior?'前案':'一年期定稿';
      else if(!prior)role=dates.length>=3?'一年期定稿':dates.length?'前案':'';
    }
    if(/\.pdf$/i.test(name)){
      const receipt=/缴费|年费|receipt/i.test(name);
      const office=/审查|restriction|election|office[._ -]?action|(?:^|[_. -])OA(?:[_. -]|$)/i.test(name)
        || (!receipt && /通知/.test(name));
      if(office && !receipt)role='审查';
      else if(receipt && !office)role='年费';
      else if(!office && !receipt){
        const published=/公开版|(?:CN|US|EP|WO|IN)\s*\d+\s*A\d?(?![a-z0-9])/i.test(name);
        const granted=/授权版|授权文本|(?:CN|US|EP|IN)\s*\d+\s*[BU]\d?(?![a-z0-9])/i.test(name);
        if(published!==granted)role=published?'公开版':'授权版';
      }
    }
    if(/\.xlsx?$/i.test(name) && /缴费|年费|annuit/i.test(name))role='年费';
    const row=document.createElement('div');row.className='assignment';
    const label=document.createElement('span');label.textContent=name;
    const member=document.createElement('select');member.setAttribute('aria-label',name+' 所属专利');member.add(new Option('选择专利',''));
    family.members.forEach((m,i)=>member.add(new Option(m.number+' · '+m.title,String(i),false,matches.length===1 && matches[0]===m)));
    const category=document.createElement('select');category.setAttribute('aria-label',name+' 归档目录');category.add(new Option('选择目录',''));
    for(const r of ['前案','一年期定稿','公开版','授权版','审查','年费','其他资料'])category.add(new Option(r,r,false,role===r));
    function assignOwner(){
      const shared=familyFolders.has(category.value);
      member.hidden=member.disabled=shared;
      row.classList.toggle('family-assignment',shared);
    }
    const result=document.createElement('div');result.className='archive-result';
    const status=document.createElement('span');
    const rename=document.createElement('button');rename.textContent='改名';rename.hidden=true;
    const job={file,member,category,row,label,status,rename,name,done:false,conflict:false};
    const clearResult=()=>{
      job.conflict=false;status.textContent='';rename.hidden=true;
      el('store').disabled=false;
    };
    const edited=()=>{assignOwner();clearResult();};
    category.onchange=member.onchange=edited;
    rename.onclick=()=>{
      const value=prompt('以新文件名归档，请保留扩展名',job.name);
      if(!value?.trim() || value.trim()===job.name)return;
      job.name=value.trim();label.textContent=job.name;clearResult();
    };
    assignOwner();
    result.append(status,rename);
    row.append(label,member,category,result);assignments.append(row);
    return job;
  });
  openArchive();
  el('store').disabled=false;
  el('store').onclick=async()=>{
    let count=0;
    el('store').disabled=el('dismiss').disabled=el('chooseArchiveFiles').disabled=true;
    el('archiveStatus').textContent='正在归档…';
    for(const job of jobs){
      job.category.disabled=job.member.disabled=job.rename.disabled=true;
    }
    try{
      for(const job of jobs){
        if(job.done || job.conflict)continue;
        const path=job.category.value;
        const shared=familyFolders.has(path);
        if(!path || (!shared && job.member.value==='')){
          job.status.textContent=path?'待选所属专利':'待选目录';
          continue;
        }
        const m=family.members[Number(job.member.value)];
        const owner=shared?{family:family.number}:{id:m.id,scope:m.scope};
        const url='/api/files?'+qs({...owner,path,action:'upload',name:job.name});
        try{
          await json(url,{method:'POST',body:job.file});
          job.done=true;
          job.status.textContent='已归档';
          count++;
        }catch(error){
          job.conflict=error.status===409;
          job.status.textContent=job.conflict?'同名，已跳过':error.message;
          job.rename.hidden=!job.conflict;
        }
      }
      const saved=jobs.filter(job=>job.done).length;
      el('archiveStatus').textContent='已归档 '+saved+' 份，未归档 '+(jobs.length-saved)+' 份。';
      if(count){
        const refresh=section==='members'?showFamilyInventory(family):renderFamilySection(family,section);
        await refresh.catch(message);
      }
    }finally{
      el('dismiss').disabled=el('chooseArchiveFiles').disabled=false;
      for(const job of jobs){
        job.category.disabled=job.done;
        job.member.disabled=job.done || job.member.hidden;
        job.rename.disabled=false;
      }
      el('store').disabled=jobs.every(job=>job.done || job.conflict);
    }
  };
};
