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

async function showFamilyInventory(family){
  const target=el('familyInventory');
  const selected=target.querySelector('select')?.value;
  const {items}=await json(familyApi('inventory',{family:family.number}));
  const bar=familyElement('div','','heading family-section-heading');
  const filter=familyElement('select');
  filter.setAttribute('aria-label','资料类型');
  filter.add(new Option('全部类型',''));
  for(const type of new Set(items.map(item=>item.type)))filter.add(new Option(type,type));
  if([...filter.options].some(option=>option.value===selected))filter.value=selected;
  bar.append(familyElement('h2','家族资料'),filter);
  target.replaceChildren(bar);
  if(!items.length){
    filter.hidden=true;
    target.append(familyElement('p','还没有归档文件。可点「归档家族文件」添加。','muted'));
    return;
  }
  const frame=familyElement('div','','tablebox inventory-table');
  const table=familyElement('table');
  const headers=table.createTHead().insertRow();
  for(const label of ['类型','文件名','归属'])headers.append(familyElement('th',label));
  const rows=table.createTBody();
  function render(){
    rows.replaceChildren();
    for(const item of items){
      if(filter.value && item.type!==filter.value)continue;
      const owner=item.family!=null?{family:item.family}:{id:item.id,scope:item.scope};
      const path=item.path.split('/').slice(0,-1).join('/');
      const url=item.original?'/reader.html?'+qs({id:item.id,library:Number(item.scope==='library'),tab:'原有 PDF'})
        :'/files.html?'+qs({...owner,path,file:item.path});
      const row=rows.insertRow();
      row.insertCell().append(familyElement('span',item.type,'badge'));
      row.insertCell().append(familyLink(item.name,url));
      row.insertCell().textContent=item.member||'家族';
    }
  }
  filter.onchange=render;
  frame.append(table);target.append(frame);
  render();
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
  const feesURL='/api/fees?'+qs({family:family.number});
  let {fees}=await json(feesURL);
  const members=family.members.filter(member=>member.scope==='ledger');
  const bar=familyElement('div','','heading family-section-heading');
  const actions=familyElement('div','','actions');
  const filter=familyElement('select');
  filter.setAttribute('aria-label','费用范围');
  filter.add(new Option('年费','annual'));
  filter.add(new Option('全部费用','all'));
  const stateFilter=familyElement('select');
  stateFilter.setAttribute('aria-label','缴费状态筛选');
  for(const [value,label] of [['all','全部状态'],['open','待缴和逾期'],['paid','已缴费']]){
    stateFilter.add(new Option(label,value));
  }
  const add=familyElement('button','新增年费','primary');
  add.disabled=!members.length;
  add.onclick=()=>editFee();
  actions.append(filter,stateFilter,add);
  bar.append(familyElement('h2','家族年费表'),actions);
  const scroller=familyElement('div','','tablebox'),table=familyElement('table');
  scroller.append(table);target.append(bar,scroller);
  if(!members.length)target.append(familyElement('p','先在「成员专利」添加专利，再登记年费。','muted'));
  const columns=['成员申请号','国家/地区','费用类型','到期日','金额','状态','缴费日','备注','操作'];
  const head=table.createTHead().insertRow();
  for(const name of columns)head.append(familyElement('th',name));
  const body=table.createTBody();
  const regions=new Map(members.map(m=>[m.id,m.region]));
  function localDate(){
    const now=new Date();
    return [now.getFullYear(),String(now.getMonth()+1).padStart(2,'0'),String(now.getDate()).padStart(2,'0')].join('-');
  }
  async function loadFees(){
    try{
      ({fees}=await json(feesURL));
      show();
    }catch{
      el('msg').textContent='保存成功。请刷新页面查看。';
    }
  }
  function editFee(fee,recordPayment=false){
    const selected=fee?.patentId ?? (members.length===1?members[0].id:'');
    const memberOptions=[['','选择成员专利'],...members.map(m=>[m.id,m.number+' · '+m.title])];
    const asOptions=values=>[...new Set(values.filter(Boolean))].map(value=>[value,value]);
    const currencies=asOptions(['CNY','USD','EUR','INR','JPY',fee?.currency]);
    const statuses=asOptions(['待缴费','已缴费','费用记录','已逾期','无需缴费',fee?.status]);
    const currencyFor=patentId=>({'美国':'USD','欧洲':'EUR','印度':'INR','日本':'JPY'})[regions.get(Number(patentId))]||'CNY';
    editForm(recordPayment?'登记缴费':fee?'编辑缴费':'新增年费',[
      ['patentId','关联专利',selected,memberOptions,true],
      ['feeType','费用类型',fee?.feeType??'年费','text',true],
      ['status','状态',recordPayment?'已缴费':fee?.status??'待缴费',statuses,true],
      ['dueDate','到期日',fee?.dueDate,'date'],
      ['amount','金额',fee?.amount,'number'],
      ['currency','币种',fee?.currency??currencyFor(selected),currencies,true],
      ['feeRegion','国家或地区',fee?.feeRegion||regions.get(Number(selected))||''],
      ['paidDate','缴费日',recordPayment?(fee?.paidDate||localDate()):fee?.paidDate,'date'],
      ['note','备注',fee?.note],
    ],async data=>{
      const patentId=Number(data.patentId);
      const payload={...data,patentId,amount:data.amount===''?null:Number(data.amount),rawValue:fee?.rawValue??''};
      const url=fee?'/api/fees?'+qs({id:fee.id}):'/api/fees';
      await json(url,bodyOptions(payload,fee?'PATCH':'POST'));
      el('msg').textContent='已保存缴费记录。';
      await loadFees();
    });
    const fields=el('form').elements;
    fields.patentId.onchange=()=>{
      fields.currency.value=currencyFor(fields.patentId.value);
      fields.feeRegion.value=regions.get(Number(fields.patentId.value))||'';
    };
    function updateDueDate(){fields.dueDate.required=fields.status.value==='待缴费';}
    fields.status.onchange=updateDueDate;updateDueDate();
  }
  function show(){
    const today=localDate();
    const displayStatus=fee=>fee.status==='待缴费' && fee.dueDate && fee.dueDate<today?'已逾期':fee.status;
    const isOpen=status=>['待缴费','已逾期'].includes(status);
    const priority=status=>({'已逾期':0,'待缴费':1})[status]??2;
    const current=fees
      .filter(f=>filter.value==='all' || /年费|维持费|续费|annual\s+fee|annuit|maintenance|renewal/i.test(f.feeType))
      .map(fee=>({fee,status:displayStatus(fee)}))
      .filter(({status})=>stateFilter.value==='all' || (stateFilter.value==='open'?isOpen(status):status==='已缴费'))
      .sort((a,b)=>priority(a.status)-priority(b.status) || (a.fee.dueDate||'9999').localeCompare(b.fee.dueDate||'9999'));
    body.replaceChildren();
    if(!current.length){
      const cell=body.insertRow().insertCell();
      cell.colSpan=columns.length;
      cell.textContent=stateFilter.value==='all'?(filter.value==='all'?'本家族暂无缴费记录':'本家族暂无年费记录'):'没有符合筛选条件的记录';
    }
    for(const {fee:f,status} of current){
      const row=body.insertRow();
      row.insertCell().append(familyLink(f.applicationNumber,'/reader.html?'+qs({id:f.patentId})));
      const amount=f.amount==null?f.rawValue:[String(f.amount),f.currency].filter(Boolean).join(' ');
      for(const value of [f.feeRegion||regions.get(f.patentId),f.feeType,f.dueDate,amount,status,f.paidDate,f.note]){
        row.insertCell().textContent=value||'—';
      }
      const edit=familyElement('button','编辑');
      edit.setAttribute('aria-label','编辑 '+f.applicationNumber+' '+f.feeType);
      edit.onclick=()=>editFee(f);
      const actions=familyElement('div','','actions fee-row-actions');
      actions.append(edit);
      if(isOpen(status)){
        const paid=familyElement('button','登记缴费');
        paid.onclick=()=>editFee(f,true);
        actions.append(paid);
      }
      const remove=familyElement('button','删除');
      remove.onclick=async()=>{
        if(!confirm('删除 '+f.applicationNumber+' 的「'+f.feeType+'」缴费记录？'))return;
        remove.disabled=true;
        try{
          await json('/api/fees?'+qs({id:f.id}),{method:'DELETE'});
          el('msg').textContent='已删除这条缴费记录。';
          await loadFees();
        }catch(error){message(error);remove.disabled=false;}
      };
      actions.append(remove);
      row.insertCell().append(actions);
    }
  }
  filter.onchange=stateFilter.onchange=show;show();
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
    const failures=[];
    for(const f of files){
      try{
        await json(familyFilesURL({family:family.number},folder,{name:f.name,action:'upload'}),{method:'POST',body:f});
        count++;
      }catch(error){failures.push(f.name+'：'+error.message);}
    }
    upload.disabled=false;
    if(count)await renderFamilySection(family,section).catch(message);
    el('msg').textContent='已上传 '+count+' 份文件。'+failures.join(' · ');
  };
  const actions=familyElement('div','','actions');
  actions.append(upload,familyLink('打开文件目录','/files.html?'+qs({family:family.number,path:folder}),'btn'),input);
  bar.append(familyElement('h2',receipts?'年费资料':folder),actions);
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
