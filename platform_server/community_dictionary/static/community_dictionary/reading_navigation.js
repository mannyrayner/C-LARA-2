(() => {
  const navigation = document.querySelector('[data-reading-keyboard]');
  if (!navigation) return;

  const passageAnchor = '#reading-passage';
  if (window.location.hash === passageAnchor) {
    const passage = document.querySelector(passageAnchor);
    const dictionaryNav = document.querySelector('.dictionary-nav');
    const stickyHeight = dictionaryNav && getComputedStyle(dictionaryNav).position === 'sticky'
      ? dictionaryNav.getBoundingClientRect().height : 0;
    if (passage) passage.style.scrollMarginTop = `${stickyHeight + 8}px`;
  }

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
    const destination = new URL(link.href);
    destination.hash = passageAnchor;
    window.location.assign(destination.href);
  });
})();
