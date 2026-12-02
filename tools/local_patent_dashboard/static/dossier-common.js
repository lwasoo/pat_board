const el=id=>document.getElementById(id);
const params=new URLSearchParams(location.search);
const escapeText=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const qs=object=>new URLSearchParams(object).toString();
async function json(url,options={}) {
  const response=await fetch(url,options);
  const result=await response.json();
  if(!response.ok)throw new Error(result.error || '请求失败');
  return result;
}
const bodyOptions=(data,method='POST')=>({method,headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
function badges(tags){return (tags||'').split('，').filter(Boolean).map(t=>'<span class="badge">'+escapeText(t)+'</span>').join(' ');}
function message(error){el('msg').textContent=error.message;}
function editForm(title,fields,save){
  const form=el('form');el('formTitle').textContent=title;el('error').textContent='';
  el('fields').replaceChildren();
  for(const [key,label,value,type='text',required=false,locked=false] of fields){
    const wrap=document.createElement('label');wrap.textContent=label;
    const input=document.createElement('input');input.name=key;input.type=type;input.value=value??'';input.required=required;input.readOnly=locked;
    wrap.append(input);el('fields').append(wrap);
  }
  el('cancel').onclick=()=>el('editor').close();
  form.onsubmit=async event=>{
    event.preventDefault();const submit=form.querySelector('.primary');submit.disabled=true;
    try{await save(Object.fromEntries(new FormData(form)));el('editor').close();}
    catch(error){el('error').textContent=error.message;}finally{submit.disabled=false;}
  };
  el('editor').showModal();
}
function tagFields(tags){
  const words=(tags||'').split('，');
  return Array.from({length:Math.max(5,words.length)},(_,i)=>['tag'+i,'关键词 '+(i+1),words[i]||'']);
}
function readTags(form){return Object.entries(form).filter(([key])=>/^tag\d+$/.test(key)).map(([,v])=>v.trim()).filter(Boolean).join('，');}
