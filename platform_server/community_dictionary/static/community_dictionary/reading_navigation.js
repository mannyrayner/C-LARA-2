(() => {
  const navigation = document.querySelector('[data-reading-keyboard]');
  if (!navigation) return;

  const keyboardControls = [
    'input', 'textarea', 'select', '[contenteditable]',
    'audio', 'video', '[data-word-listen]', 'dialog', '[aria-modal="true"]',
    '[role="textbox"]', '[role="slider"]', '[role="spinbutton"]',
  ].join(', ');

  document.addEventListener('keydown', event => {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
    if (event.defaultPrevented || event.repeat || event.isComposing ||
        event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    if (event.target instanceof Element && event.target.closest(keyboardControls)) return;

    const link = navigation.querySelector(`a[aria-keyshortcuts="${event.key}"]`);
    if (!link) return;

    event.preventDefault();
    link.click();
  });
})();
