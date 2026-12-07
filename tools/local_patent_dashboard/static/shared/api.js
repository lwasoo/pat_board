const dataVersionMeta=document.querySelector('meta[name="patent-data-version"]');
function appFetch(url,options={}){
  if(!options.method || options.method==='GET')return fetch(url,options);
  const headers=new Headers(options.headers);
  headers.set('X-Patent-Data-Version',dataVersionMeta.content);
  return fetch(url,{...options,headers});
}
