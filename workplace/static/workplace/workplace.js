document.querySelectorAll('.organization-picker').forEach(picker => {
  const input = picker.querySelector('.organization-search');
  const select = picker.querySelector('select');
  const status = picker.querySelector('.lookup-status');
  if (!input || select.disabled) return;
  let controller;
  async function search() {
    controller?.abort();
    const query = input.value.trim();
    if (query.length < 2) { status.textContent = 'Введите минимум 2 символа.'; return; }
    controller = new AbortController();
    const current = controller;
    status.textContent = 'Поиск…';
    try {
      const response = await fetch(`${select.dataset.lookup}?q=${encodeURIComponent(query)}`, {
        signal: current.signal, headers: {Accept: 'application/json'}
      });
      if (!response.ok || response.redirected) throw new Error('Поиск недоступен.');
      const {results} = await response.json();
      const selected = select.selectedOptions[0];
      const saved = selected?.value ? new Option(selected.text, selected.value, true, true) : null;
      select.replaceChildren(new Option('---------', ''));
      if (saved) select.add(saved);
      for (const row of results) {
        if (String(row.id) !== saved?.value) select.add(new Option(row.text, row.id));
      }
      if (!saved) select.value = '';
      status.textContent = results.length ? `Найдено: ${results.length}. Выберите запись в списке.` : 'Ничего не найдено.';
      select.focus();
    } catch (error) {
      if (error.name !== 'AbortError') status.textContent = 'Не удалось выполнить поиск. Попробуйте ещё раз.';
    }
  }
  picker.querySelector('.organization-find').addEventListener('click', search);
  input.addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); search(); } });
});
