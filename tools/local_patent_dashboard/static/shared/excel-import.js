function bindExcelImport(trigger, input, refresh, report) {
  const dialog = document.createElement('dialog');
  dialog.className = 'excel-import';
  dialog.setAttribute('aria-labelledby', 'excelImportTitle');
  dialog.innerHTML = `
    <form>
      <h2 id="excelImportTitle">Excel 批量导入</h2>
      <p>选表 → 核对预览 → 确认导入。更新已有专利时，空白单元格保留原值。</p>
      <details>
        <summary>怎么填表</summary>
        <ol>
          <li><a href="/api/patents/template" download="专利导入模板.xlsx">下载 Excel 模板</a>。已有「专利家族」格式的台账也可直接用。</li>
          <li>用「申请号」匹配已有记录。新增专利还要填写「专利名称」，同一家族使用相同的「专利族编号」。日期用 YYYY-MM-DD。</li>
          <li>在「缴费台账」按每笔费用一行填写，使用对应专利的申请号。新增费用时记录编号留空。</li>
        </ol>
      </details>
      <label for="${input.id}">选择 .xlsx 文件（最多 10 MB）</label>
      <div class="excel-import-input"></div>
      <p role="status" class="excel-import-status"></p>
      <div class="excel-import-details"></div>
      <div class="dialog-actions">
        <button class="secondary" type="button">关闭</button>
        <button class="primary" type="submit" disabled>确认导入</button>
      </div>
    </form>`;
  const form = dialog.querySelector('form');
  const status = dialog.querySelector('[role=status]');
  const details = dialog.querySelector('.excel-import-details');
  const close = dialog.querySelector('[type=button]');
  const submit = dialog.querySelector('[type=submit]');
  let preview, sequence = 0;
  const feeChoices = new Map();
  input.hidden = false;
  dialog.querySelector('.excel-import-input').append(input);
  document.body.append(dialog);

  function node(tag, text) {
    const line = document.createElement(tag);
    if (text) line.textContent = text;
    return line;
  }

  function showRows(title, rows, describe, open = false) {
    if (!rows.length) return;
    const group = node('details');
    group.open = open;
    const list = node('ul');
    for (const row of rows) {
      const item = node('li', [row.location, row.applicationNumber, row.title].filter(Boolean).join(' · '));
      for (const line of describe(row)) item.append(node('div', line));
      list.append(item);
    }
    group.append(node('summary', title), list);
    details.append(group);
  }

  function showSkipped(result, label = '将跳过') {
    showRows(`${label} ${result.skipped.length} 项`, result.skipped, row => [row.reason], true);
  }

  function feeDescription(fee) {
    const amount = fee.amount == null ? fee.rawValue : [fee.amount, fee.currency].join(' ');
    return [fee.feeType, fee.feeRegion, fee.dueDate, amount, fee.status, fee.paidDate, fee.note].filter(Boolean).join(' · ');
  }

  function showFeeConflicts(result) {
    if (!result.feeConflicts.length) return;
    const group = node('details');
    group.open = true;
    group.append(node('summary', '核对疑似重复费用（'+result.feeConflicts.length+' 条）'));
    const list = node('ul');
    for (const row of result.feeConflicts) {
      const item = node('li');
      item.append(node('strong', [row.location, row.applicationNumber].filter(Boolean).join(' · ')));
      item.append(node('div', 'Excel 这一笔　'+feeDescription(row.incoming)));
      const choose = node('select');
      choose.setAttribute('aria-label', (row.location || row.applicationNumber)+' 费用处理方式');
      choose.add(new Option('跳过这一笔', ''));
      choose.add(new Option('作为新费用加入', 'add'));
      for (const previous of row.existing) {
        item.append(node('div', '台账已有　'+feeDescription(previous.fee)+(previous.editable?'':'（保留现有记录）')));
        if (previous.editable) choose.add(new Option('更新 '+feeDescription(previous.fee), String(previous.id)));
      }
      choose.onchange = () => {
        if (choose.value) feeChoices.set(row.index, choose.value === 'add' ? 'add' : Number(choose.value));
        else feeChoices.delete(row.index);
      };
      item.append(choose);list.append(item);
    }
    group.append(list);details.append(group);
  }

  async function request(file, token) {
    const headers = token ? {'X-Import-Preview': token} : {};
    let body = file;
    if (token && feeChoices.size) {
      const choices = new Blob([JSON.stringify(Object.fromEntries(feeChoices))]);
      headers['X-Fee-Choice-Bytes'] = String(choices.size);
      body = new Blob([choices, file]);
    }
    const response = await appFetch('/api/patents/excel' + (token ? '' : '?preview=1'), {method:'POST', headers, body});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || '读取 Excel 失败。');
    return result;
  }

  async function selectFile() {
    const ticket = ++sequence;
    const file = input.files[0];
    preview = null;
    feeChoices.clear();
    submit.disabled = true;
    status.textContent = '';
    details.replaceChildren();
    if (!file) return;
    if (!/\.xlsx$/i.test(file.name) || file.size === 0 || file.size > 10 * 1024 * 1024) {
      status.textContent = '请选择非空的 .xlsx 文件，大小不超过 10 MB。';
      return;
    }
    status.textContent = '正在读取导入预览…';
    try {
      const result = await request(file);
      if (ticket !== sequence) return;
      preview = result;
      submit.disabled = !result.imported && !result.feeImported && !result.feePending;
      status.textContent = `将新增 ${result.added} 件、更新 ${result.updated} 件，${result.unchanged} 件相同。费用将新增 ${result.feeAdded} 条、更新 ${result.feeUpdated} 条，${result.feeUnchanged} 条相同。`;
      showFeeConflicts(result);
      showSkipped(result);
      const familyChanged = row => row.changes.some(change => change.field === '专利族编号');
      const moves = result.items.filter(familyChanged);
      const format = row => row.changes.map(c => `${c.field}：${c.before ?? '空'} → ${c.after ?? '空'}`);
      showRows(`变更所属家族（${moves.length} 件）`, moves, format, true);
      showRows('更新费用明细', result.feeUpdates, format);
      showRows('其他更新明细', result.items.filter(row => row.changes.length && !familyChanged(row)), format);
      showRows('新增专利', result.items.filter(row => !row.changes.length), row => [`归入家族 ${row.family}`]);
    } catch (error) {
      if (ticket === sequence) status.textContent = error.message;
    }
  }

  trigger.onclick = () => {
    input.value = '';
    selectFile();
    dialog.showModal();
  };
  input.onchange = selectFile;
  close.onclick = () => dialog.close();
  dialog.oncancel = event => {
    if (close.disabled) event.preventDefault();
  };
  form.onsubmit = async event => {
    event.preventDefault();
    if (!preview || submit.disabled) return;
    submit.disabled = input.disabled = close.disabled = true;
    status.textContent = '正在导入…';
    let result;
    try {
      result = await request(input.files[0], preview.token);
    } catch (error) {
      await selectFile();
      status.prepend(error.message + ' ');
      return;
    } finally {
      input.disabled = close.disabled = false;
    }

    const skipped = result.skipped.length ? ` 跳过 ${result.skipped.length} 项。` : '';
    const summary = `已新增 ${result.added} 件、更新 ${result.updated} 件，已写入 ${result.feeImported} 条费用记录。${skipped}`;
    status.textContent = summary;
    details.replaceChildren();
    showSkipped(result, '已跳过');
    input.value = '';
    try {
      await refresh();
      report(summary);
    } catch (error) {
      status.textContent = `${summary} 请刷新页面查看结果。`;
    }
  };
}
