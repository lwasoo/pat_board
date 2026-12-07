let families=[], family;
let selected=params.get('family');
let section=familyTabs.has(params.get('tab'))?params.get('tab'):'members';
function render(){
  const term=el('search').value.trim().toLowerCase();
  const display=family?family.members:families;
  const headers=family?['专利名称','申请号 / 公开号','申请日','发明人','状态','标签']:['家族编号','简要名称','最早申请日','发明人','成员数','标签'];
  el('head').innerHTML='<tr>'+headers.map(t=>'<th>'+t+'</th>').join('')+'</tr>';
  const compact=numberKey(term);
  const rows=display.filter(row=>{
    const members=row.members||[];
    const text=[row.number,row.name,row.title,row.publication,row.inventors,row.tags,
      ...members.flatMap(member=>[member.title,member.number,member.publication,member.tags])];
    const numbers=[row.number,row.publication,...members.flatMap(member=>[member.number,member.publication])];
    return text.join(' ').toLowerCase().includes(term) || numbers.some(value=>numberKey(value).includes(compact));
  });
  el('rows').innerHTML=rows.map(r=>{
    const href=family?'/reader.html?'+qs({id:r.id,library:Number(r.scope==='library')}):'/?'+qs({family:r.number});
    const link=t=>'<a href="'+escapeText(href)+'">'+escapeText(t)+'</a>';
    const cells=family?[link(r.title),escapeText([r.number,r.publication].filter(Boolean).join(' / '))]:[link(r.number),link(r.name)];
    cells.push(escapeText(r.filed||'—'),escapeText(r.inventors||'—'),family?escapeText(r.status||'—'):r.members.length,badges(r.tags));
    return '<tr>'+cells.map(c=>'<td>'+c+'</td>').join('')+'</tr>';
  }).join('') || '<tr><td colspan="6">暂无匹配记录</td></tr>';
}
async function load(){
  const catalog=await json('/api/family');
  families=catalog.families;family=families.find(f=>f.number===selected);
  const duplicate=el('duplicateApplications');
  const groups=catalog.duplicateApplications;
  duplicate.hidden=!!family || !groups.length;
  duplicate.replaceChildren(familyElement('summary','待核对的重复申请号（'+groups.length+' 组）'));
  for(const group of groups){
    const line=familyElement('p');
    group.forEach((entry,index)=>{
      if(index)line.append(' · ');
      line.append(familyLink(entry.number+' · '+entry.title+'（'+entry.family+'）',
        '/reader.html?'+qs({id:entry.id})));
    });
    duplicate.append(line);
  }
  const feeLink=el('currentFees');
  feeLink.hidden=!family;
  feeLink.href=family?familyURL(family.number,'fees'):'/';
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
