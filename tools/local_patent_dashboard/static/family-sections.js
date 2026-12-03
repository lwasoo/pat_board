const familyTabs=new Map([
  ['members','成员专利'],['published','公开版'],['granted','授权版'],['fees','年费表']
]);
const familyFolders=new Set(['公开版','授权版','年费']);
const familyURL=(family,tab='members')=>'/?'+qs({family,tab});
const familyFilesURL=(owner,path,extra={})=>'/api/files?'+qs({...owner,path,...extra});
const familyApi=(action,query)=>'/api/family?'+qs({action,...query});

function familyElement(tag,text='',className=''){
  const element=document.createElement(tag);
  if(text)element.textContent=text;
  if(className)element.className=className;
  return element;
}
function familyLink(label,href,className){
  const link=familyElement('a',label,className);
  link.href=href;
  return link;
}

function renderFamilyTabs(number,section){
  el('familyTabs').replaceChildren(...[...familyTabs].map(([key,label])=>{
    const link=familyLink(label,familyURL(number,key),'btn');
    if(key===section)link.setAttribute('aria-current','page');
    return link;
  }));
}

async function renderFamilySection(family,section){
  const panel=el('familyContent');
  const fees=section==='fees';
  const folder=fees?'年费':familyTabs.get(section);
  const files=familyElement('section');
  const items=json(familyApi('attachments',{family:family.number,section:folder}));
  panel.replaceChildren();
  if(fees){
    const table=familyElement('section');
    panel.append(table,files);
    await Promise.all([showFamilyFees(family,table),items.then(data=>showFamilyFiles(family,folder,data.items,files))]);
  }else{
    panel.append(files);
    showFamilyFiles(family,folder,(await items).items,files);
  }
}

async function showFamilyFees(family,target){
  const {fees}=await json('/api/fees?'+qs({family:family.number}));
  const bar=familyElement('div','','heading family-section-heading');
  const actions=familyElement('div','','actions');
  const filter=familyElement('select');
  filter.setAttribute('aria-label','费用范围');
  filter.add(new Option('年费','annual'));
  filter.add(new Option('全部费用','all'));
  actions.append(filter,familyLink('管理缴费','/index.html?'+qs({view:'fees',family:family.number}),'btn'));
  bar.append(familyElement('h2','家族年费表'),actions);
  const scroller=familyElement('div','','tablebox'),table=familyElement('table');
  scroller.append(table);target.append(bar,scroller);
  const columns=['成员申请号','国家/地区','费用类型','到期日','金额','状态','缴费日','备注'];
  const head=table.createTHead().insertRow();
  for(const name of columns)head.append(familyElement('th',name));
  const body=table.createTBody();
  const regions=new Map(family.members.filter(m=>m.scope==='ledger').map(m=>[m.id,m.region]));
  function show(){
    const current=fees.filter(f=>filter.value==='all' || /年费|维持费|续费|annual\s+fee|annuit|maintenance|renewal/i.test(f.feeType));
    const now=new Date();
    const today=[now.getFullYear(),String(now.getMonth()+1).padStart(2,'0'),String(now.getDate()).padStart(2,'0')].join('-');
    body.replaceChildren();
    if(!current.length){
      const cell=body.insertRow().insertCell();
      cell.colSpan=columns.length;
      cell.textContent=filter.value==='all'?'本家族暂无缴费记录':'本家族暂无年费记录';
    }
    for(const f of current){
      const row=body.insertRow();
      row.insertCell().append(familyLink(f.applicationNumber,'/reader.html?'+qs({id:f.patentId})));
      const amount=f.amount==null?f.rawValue:[f.amount,f.currency].filter(Boolean).join(' ');
      const status=f.status==='待缴费' && f.dueDate && f.dueDate<today?'已逾期':f.status;
      for(const value of [f.feeRegion||regions.get(f.patentId),f.feeType,f.dueDate,amount,status,f.paidDate,f.note]){
        row.insertCell().textContent=value||'—';
      }
    }
  }
  filter.onchange=show;show();
}

function showFamilyFiles(family,folder,items,target){
  const receipts=folder==='年费';
  const displayed=receipts?items:items.filter(item=>/\.pdf$/i.test(item.name));
  const bar=familyElement('div','','heading family-section-heading');
  const input=familyElement('input');input.type='file';input.multiple=true;input.hidden=true;
  if(!receipts)input.accept='.pdf';
  const upload=familyElement('button',receipts?'上传表格或凭证':'上传'+folder);
  upload.onclick=()=>input.click();
  input.onchange=async()=>{
    const files=[...input.files];input.value='';upload.disabled=true;
    let count=0;
    try{
      for(const f of files){
        await json(familyFilesURL({family:family.number},folder,{name:f.name,action:'upload'}),{method:'POST',body:f});
        count++;
      }
      if(count)el('msg').textContent='已上传 '+count+' 份文件。';
    }catch(error){message(error);}
    finally{
      upload.disabled=false;
      if(count)await renderFamilySection(family,section).catch(message);
    }
  };
  bar.append(familyElement('h2',receipts?'年费资料':folder),upload,input);
  target.replaceChildren(bar);
  if(!displayed.length){target.append(familyElement('p','暂无'+(receipts?'年费资料':folder),'muted'));return;}
  const preview=familyElement('section','','family-preview');
  const list=familyElement('div','','family-file-list');
  const box=familyElement('div','','panel split family-files');
  box.append(list,preview);target.append(box);
  let opened=0;
  async function show(item,button){
    const ticket=++opened;
    for(const other of list.querySelectorAll('button'))other.setAttribute('aria-pressed',String(other===button));
    const owner=item.family!=null?{family:item.family}:{id:item.id,scope:item.scope};
    const actions=familyElement('div','','actions');
    const download=familyLink('下载',familyFilesURL(owner,item.path,{action:'download'}));
    download.download=item.name;
    actions.append(download);
    if(item.family!=null){
      const remove=familyElement('button','删除');
      remove.onclick=async()=>{
        if(!confirm('删除「'+item.name+'」？'))return;
        try{
          await json(familyFilesURL(owner,item.path),{method:'DELETE'});
          await renderFamilySection(family,section);
        }catch(error){message(error);}
      };
      actions.append(remove);
    }else{
      actions.append(familyLink('查看原归档目录','/files.html?'+qs({...owner,path:item.path.split('/').slice(0,-1).join('/')})));
    }
    preview.replaceChildren(familyElement('h3',item.name),actions);
    if(/\.(pdf|png|jpe?g|txt)$/i.test(item.name)){
      const frame=familyElement('iframe','','preview');
      frame.title=item.name;
      frame.src=familyFilesURL(owner,item.path,{action:'preview'});
      preview.append(frame);
    }else if(/\.xlsx$/i.test(item.name)){
      const {sheets}=await json(familyApi('sheet',{...owner,path:item.path}));
      if(ticket!==opened)return;
      for(const [name,rows] of Object.entries(sheets)){
        const details=familyElement('details');details.open=preview.querySelector('details')===null;
        const box=familyElement('div','','tablebox'),table=familyElement('table');
        for(const values of rows){
          const row=table.insertRow();
          for(const value of values)row.insertCell().textContent=value??'';
        }
        box.append(table);details.append(familyElement('summary',name+' · 预览'),box);
        preview.append(details);
      }
    }
  }
  for(const [index,item] of displayed.entries()){
    const button=familyElement('button',item.name);
    button.setAttribute('aria-pressed','false');
    if(item.member)button.append(familyElement('small',item.member,'muted'));
    button.onclick=()=>show(item,button).catch(message);
    list.append(button);
    if(index===0)show(item,button).catch(message);
  }
}
