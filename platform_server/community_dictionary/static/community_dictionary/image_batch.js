(() => {
    const instructions = document.querySelector('#id_instructions');
    if (!instructions) return;

    document.querySelectorAll('[data-batch-entry]').forEach((button) => {
        button.hidden = false;
        button.addEventListener('click', () => {
            const entry = button.dataset.batchEntry;
            const prefix = new RegExp(`^\\s*${entry}\\s*\\|`);
            const lines = instructions.value.split('\n');
            const index = lines.findIndex((line) => prefix.test(line));
            if (index < 0) {
                const previous = instructions.value.trimEnd();
                instructions.value = [previous, `${entry} | `].filter(Boolean).join('\n');
            }
            const caret = index < 0
                ? instructions.value.length
                : lines.slice(0, index + 1).join('\n').length;
            instructions.focus();
            instructions.setSelectionRange(caret, caret);
        });
    });
})();
