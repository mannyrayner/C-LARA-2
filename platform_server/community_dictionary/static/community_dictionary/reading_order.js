/* Progressive enhancement: checkbox DOM order is also the submitted order. */
document.addEventListener('DOMContentLoaded', () => {
  const form = document.querySelector('.reading-order-form');
  if (!form) return;
  const list = form.querySelector('[data-reading-list]');
  const rows = () => [...list.querySelectorAll('.reading-order-item')];
  const checked = row => row.querySelector('input[name="entries"]').checked;
  form.querySelectorAll('.reading-order-enhancement').forEach(el => { el.hidden = false; });
  const update = () => {
    const selected = rows().filter(checked);
    rows().forEach(row => {
      const index = selected.indexOf(row);
      const position = row.querySelector('[data-reading-position]');
      position.textContent = index < 0 ? '' : String(index + 1);
      position.hidden = index < 0;
      row.querySelector('[data-reading-move="up"]').disabled = index <= 0;
      row.querySelector('[data-reading-move="down"]').disabled = index < 0 || index === selected.length - 1;
    });
  };
  list.addEventListener('change', update);
  list.addEventListener('click', event => {
    const button = event.target.closest('[data-reading-move]');
    if (!button || button.disabled) return;
    const row = button.closest('.reading-order-item');
    const selected = rows().filter(checked);
    const index = selected.indexOf(row);
    if (button.dataset.readingMove === 'up' && index > 0) {
      list.insertBefore(row, selected[index - 1]);
    } else if (button.dataset.readingMove === 'down' && index + 1 < selected.length) {
      selected[index + 1].after(row);
    }
    update();
    button.focus();
  });
  form.querySelector('[data-reading-filter]').addEventListener('input', event => {
    const query = event.target.value.trim().toLocaleLowerCase();
    rows().forEach(row => { row.hidden = !row.querySelector('label').textContent.toLocaleLowerCase().includes(query); });
  });
  form.querySelector('[data-reading-select]').addEventListener('click', () => {
    rows().filter(row => !row.hidden).forEach(row => { row.querySelector('input').checked = true; });
    update();
  });
  form.querySelector('[data-reading-clear]').addEventListener('click', () => {
    rows().forEach(row => { row.querySelector('input').checked = false; });
    update();
  });
  update();
});
