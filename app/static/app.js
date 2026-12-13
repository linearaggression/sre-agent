const form=document.querySelector('#investigation-form');
const runButton=document.querySelector('#run');
const steps=document.querySelector('#steps');
const progress=document.querySelector('#progress-section');
const resultSection=document.querySelector('#result-section');
const statusLabel=document.querySelector('#run-status');

function addStep(title,detail=''){
  const li=document.createElement('li');li.textContent=title;
  if(detail){const small=document.createElement('span');small.className='step-detail';small.textContent=detail;li.append(small)}
  steps.append(li);
}
function renderList(title,items){
  const section=document.createElement('section');section.className='report-block';
  const heading=document.createElement('h3');heading.textContent=title;section.append(heading);
  if(!items?.length){const p=document.createElement('p');p.className='empty';p.textContent='Не обнаружено';section.append(p)}
  else{const ul=document.createElement('ul');for(const item of items){const li=document.createElement('li');li.textContent=item;ul.append(li)}section.append(ul)}
  document.querySelector('#result').append(section);
}
function renderReport(report){
  const root=document.querySelector('#result');root.replaceChildren();
  const summary=document.createElement('section');summary.className='report-block';
  const sh=document.createElement('h3');sh.textContent='Описание';const p=document.createElement('p');p.textContent=report.summary;summary.append(sh,p);root.append(summary);
  renderList('Затронутые ресурсы',report.resources);
  renderList('Факты и доказательства',report.facts);
  renderList('Предполагаемые причины',report.hypotheses);
  renderList('Рекомендации',report.recommendations);
  renderList('Ограничения',report.limitations);
  resultSection.classList.remove('hidden');
}
form.addEventListener('submit',async(event)=>{
  event.preventDefault();runButton.disabled=true;steps.replaceChildren();document.querySelector('#result').replaceChildren();
  resultSection.classList.add('hidden');progress.classList.remove('hidden');statusLabel.textContent='Выполняется';
  try{
    const response=await fetch('/api/investigate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({problem:document.querySelector('#problem').value})});
    if(!response.ok)throw new Error((await response.text())||`HTTP ${response.status}`);
    const reader=response.body.getReader();const decoder=new TextDecoder();let buffer='';
    while(true){const {value,done}=await reader.read();if(done)break;buffer+=decoder.decode(value,{stream:true});
      const chunks=buffer.split('\n\n');buffer=chunks.pop();
      for(const chunk of chunks){const line=chunk.split('\n').find(x=>x.startsWith('data: '));if(!line)continue;const event=JSON.parse(line.slice(6));
        if(event.type==='step')addStep(`Запрашиваю ${event.tool}`,JSON.stringify(event.arguments));
        if(event.type==='observation'){
          const previous=steps.lastElementChild;if(previous){const detail=document.createElement('span');detail.className='step-detail';detail.textContent=event.result?.error?`Ошибка: ${event.result.error}`:'Данные получены';previous.append(detail)}
        }
        if(event.type==='error')addStep(`Ошибка: ${event.message}`);
        if(event.type==='result'){renderReport(event.result);statusLabel.textContent='Завершено'}
      }
    }
  }catch(error){addStep(`Не удалось выполнить расследование: ${error.message}`);statusLabel.textContent='Ошибка'}
  finally{runButton.disabled=false}
});

fetch('/api/health').then(r=>r.json()).then(data=>{
  document.querySelector('#model-badge').textContent=`Модель: ${data.model==='mock'?'заглушка':data.model==='ollama'?'Ollama · локальная':data.model}`;
  document.querySelector('#cluster-mode').textContent=data.kubernetes_mode==='cluster'?'Подключение внутри кластера':'Подключение через kubeconfig';
}).catch(()=>{});
