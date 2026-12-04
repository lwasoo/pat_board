function bindExcelImport(trigger, input, refresh, report) {
  const dialog = document.createElement('dialog');
  dialog.className = 'excel-import';
  dialog.setAttribute('aria-labelledby', 'excelImportTitle');
  dialog.innerHTML = `
    <form>
      <h2 id="excelImportTitle">Excel 批量导入</h2>
      <ol>
        <li><a href="/api/patents/template" download="专利导入模板.xlsx">下载 Excel 模板</a>，在「专利台账」里每件专利填一行。已有「专利家族」格式的台账也可直接导入。</li>
        <li>填写「申请号」和「专利名称」。同一家族填写相同的「专利族编号」，日期用 YYYY-MM-DD。</li>
        <li>有费用记录时填「费用汇总」，「关联申请号」要与台账中的申请号一致。</li>
      </ol>
      <p class="import-update-note">相同申请号会更新旧记录。重新导入前，请检查是否保留了已有信息。</p>
      <label for="${input.id}">选择 .xlsx 文件（最多 10 MB）</label>
      <div class="excel-import-input"></div>
      <p role="status" class="excel-import-status"></p>
      <p>导入完成后，进入对应家族，用「归档家族文件」添加 Word、PDF 和凭证。</p>
      <div class="dialog-actions">
        <button class="secondary" type="button">关闭</button>
        <button class="primary" type="submit" disabled>确认导入</button>
      </div>
    </form>`;
  const form = dialog.querySelector('form');
  const status = dialog.querySelector('[role=status]');
  const close = dialog.querySelector('[type=button]');
  const submit = dialog.querySelector('[type=submit]');
  input.hidden = false;
  dialog.querySelector('.excel-import-input').append(input);
  document.body.append(dialog);

  function selectFile() {
    const file = input.files[0];
    status.textContent = !file ? '' : !/\.xlsx$/i.test(file.name)
      ? '请选择 .xlsx 文件。'
      : file.size === 0 || file.size > 10 * 1024 * 1024 ? 'Excel 文件为空或超过 10 MB。' : '';
    submit.disabled = !file || !!status.textContent;
  }
  trigger.onclick = () => {
    input.value = '';
    selectFile();
    dialog.showModal();
  };
  input.onchange = selectFile;
  close.onclick = () => dialog.close();
  dialog.oncancel = (event) => {
    if (close.disabled) event.preventDefault();
  };
  form.onsubmit = async (event) => {
    event.preventDefault();
    const file = input.files[0];
    if (!file || submit.disabled) return;
    submit.disabled = input.disabled = close.disabled = true;
    status.textContent = '正在导入…';
    let result;
    try {
      const response = await fetch('/api/patents/excel', {method: 'POST', body: file});
      result = await response.json();
      if (!response.ok) throw new Error(result.error || '导入失败。');
    } catch (error) {
      status.textContent = error.message;
      submit.disabled = input.disabled = close.disabled = false;
      return;
    }

    const skipped = result.feeSkipped
      ? ` ${result.feeSkipped} 条费用未找到对应申请号，已跳过。` : '';
    const summary = `已导入或更新 ${result.imported} 件专利、${result.feeImported} 条费用记录。${skipped}`;
    status.textContent = summary;
    input.value = '';
    try {
      await refresh();
      report(summary);
    } catch (error) {
      status.textContent = `${summary} 页面刷新失败，请重新打开页面查看。`;
    } finally {
      input.disabled = close.disabled = false;
    }
  };
}
