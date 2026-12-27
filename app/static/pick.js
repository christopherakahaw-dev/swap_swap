// Clicking an index fills the next free choice and previews it on the timetable.
const choices = [...document.querySelectorAll('select[name="choice"]')];
const buttons = [...document.querySelectorAll('.pick')];

function refresh() {
  const picked = choices.map((s) => s.value);
  for (const button of buttons) {
    const rank = picked.indexOf(button.dataset.index) + 1;
    button.hidden = false;
    button.setAttribute('aria-pressed', rank > 0);
    button.textContent = button.dataset.index + (rank ? ` · choice ${rank}` : '');
    button.disabled = !rank && !picked.includes('');
  }
  for (const block of document.querySelectorAll('[data-preview]')) {
    block.hidden = !picked.includes(block.dataset.preview);
  }
}

for (const button of buttons) {
  button.addEventListener('click', () => {
    const index = button.dataset.index;
    let picked = choices.map((s) => s.value).filter(Boolean);
    picked = picked.includes(index) ? picked.filter((p) => p !== index) : [...picked, index];
    choices.forEach((s, i) => { s.value = picked[i] || ''; });
    refresh();
  });
}
choices.forEach((s) => s.addEventListener('change', refresh));
refresh();
