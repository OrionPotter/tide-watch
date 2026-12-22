(function () {
  function escapeHtml(value) {
    return String(value ?? '')
      .replaceAll('&', '&amp;')
      .replaceAll('<', '&lt;')
      .replaceAll('>', '&gt;')
      .replaceAll('"', '&quot;')
      .replaceAll("'", '&#39;');
  }

  function safeUrl(value, allowedProtocols) {
    const raw = String(value ?? '').trim();
    if (!raw) return '';
    if (/[\u0000-\u001f\u007f]/.test(raw)) return '';
    if (raw.startsWith('#')) return raw;
    let parsed;
    try {
      parsed = new URL(raw, window.location.origin);
    } catch (error) {
      return '';
    }
    const allowed = allowedProtocols || ['http:', 'https:'];
    if (!allowed.includes(parsed.protocol)) return '';
    if (raw.startsWith('/') || raw.startsWith('./') || raw.startsWith('../')) {
      return raw;
    }
    return parsed.href;
  }

  const BLOCKED_TAGS = new Set([
    'SCRIPT', 'STYLE', 'IFRAME', 'FRAME', 'FRAMESET', 'OBJECT', 'EMBED',
    'LINK', 'META', 'BASE', 'FORM', 'INPUT', 'BUTTON', 'TEXTAREA', 'SELECT',
    'OPTION', 'SVG', 'MATH', 'TEMPLATE', 'NOSCRIPT', 'AUDIO', 'VIDEO', 'SOURCE',
  ]);
  const URL_ATTRS = new Set(['href', 'src', 'xlink:href', 'action', 'formaction', 'poster', 'background']);

  function sanitizeHtml(html) {
    if (!html) return '';
    const parser = new DOMParser();
    const doc = parser.parseFromString(String(html), 'text/html');
    const elements = Array.from(doc.body.querySelectorAll('*'));
    elements.forEach(element => {
      if (BLOCKED_TAGS.has(element.tagName)) {
        element.remove();
        return;
      }
      Array.from(element.attributes).forEach(attribute => {
        const name = attribute.name.toLowerCase();
        if (
          name.startsWith('on') ||
          name === 'style' ||
          name === 'srcdoc' ||
          name === 'srcset' ||
          name === 'dynsrc' ||
          name === 'lowsrc'
        ) {
          element.removeAttribute(attribute.name);
          return;
        }
        if (URL_ATTRS.has(name)) {
          const isLink = element.tagName === 'A' && name === 'href';
          const safe = safeUrl(attribute.value, isLink ? ['http:', 'https:', 'mailto:'] : ['http:', 'https:']);
          if (!safe) {
            element.removeAttribute(attribute.name);
          } else {
            element.setAttribute(attribute.name, safe);
          }
        }
      });
    });
    return doc.body.innerHTML;
  }

  function renderSafeMarkdown(markdown) {
    const text = String(markdown ?? '');
    if (typeof window.marked !== 'undefined' && typeof window.marked.parse === 'function') {
      try {
        return sanitizeHtml(window.marked.parse(text));
      } catch (error) {
        console.error(error);
      }
    }
    return `<p>${escapeHtml(text).replace(/\n/g, '<br>')}</p>`;
  }

  function getStack() {
    let stack = document.querySelector('.toast-stack');
    if (!stack) {
      stack = document.createElement('div');
      stack.className = 'toast-stack';
      document.body.appendChild(stack);
    }
    return stack;
  }

  window.escapeHtml = escapeHtml;
  window.safeUrl = safeUrl;
  window.sanitizeHtml = sanitizeHtml;
  window.renderSafeMarkdown = renderSafeMarkdown;

  window.showToast = function showToast(message, type = 'info', title) {
    const stack = getStack();
    const toast = document.createElement('div');
    toast.className = `toast-card ${type}`;
    const resolvedTitle = title || (type === 'success' ? '成功' : type === 'error' ? '错误' : '提示');
    const titleEl = document.createElement('div');
    titleEl.className = 'toast-title';
    titleEl.textContent = resolvedTitle;
    const messageEl = document.createElement('div');
    messageEl.className = 'toast-message';
    messageEl.textContent = String(message ?? '');
    toast.appendChild(titleEl);
    toast.appendChild(messageEl);
    stack.appendChild(toast);

    requestAnimationFrame(() => toast.classList.add('is-visible'));

    setTimeout(() => {
      toast.classList.remove('is-visible');
      setTimeout(() => toast.remove(), 220);
    }, 2600);
  };
})();
