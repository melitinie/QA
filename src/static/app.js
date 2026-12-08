/* Свой интерфейс: общается с POST /chat и GET /health на том же origin. */
(() => {
  'use strict';

  const chat = document.getElementById('chat');
  const form = document.getElementById('form');
  const input = document.getElementById('input');
  const sendButton = document.getElementById('send');
  const clearButton = document.getElementById('clear');
  const examples = document.getElementById('examples');
  const status = document.getElementById('status');
  const statusText = document.getElementById('statusText');

  const welcome = chat.querySelector('.welcome').cloneNode(true);
  const exampleQuestions = [
    'Какие документы нужны для визы?',
    'Сколько стоит обучение на менеджменте?',
    'Есть ли общежитие для иностранных студентов?',
    'Сколько стоит магистратура и какие нужны документы?',
  ];

  const routeLabels = {
    rag: 'Документы',
    sql: 'База программ',
    hybrid: 'Документы + БД',
  };

  let busy = false;
  let activeController = null;

  // ---------- безопасный минимальный Markdown ----------

  function escapeHtml(value) {
    return String(value ?? '')
      .replaceAll('&', '&amp;')
      .replaceAll('<', '&lt;')
      .replaceAll('>', '&gt;')
      .replaceAll('"', '&quot;')
      .replaceAll("'", '&#39;');
  }

  function renderInline(text) {
    const codeParts = [];
    let html = escapeHtml(text).replace(/`([^`]+)`/g, (_match, code) => {
      codeParts.push(`<code>${code}</code>`);
      return `\u0000${codeParts.length - 1}\u0000`;
    });
    html = html
      .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
      .replace(/(^|[^*])\*([^*]+)\*/g, '$1<em>$2</em>');
    return html.replace(/\u0000(\d+)\u0000/g, (_match, index) => codeParts[Number(index)] || '');
  }

  function renderMarkdown(text) {
    const lines = String(text ?? '').replace(/\r\n?/g, '\n').split('\n');
    const blocks = [];
    let paragraph = [];
    let list = null;

    const flushParagraph = () => {
      if (paragraph.length) {
        blocks.push(`<p>${paragraph.map(renderInline).join('<br>')}</p>`);
        paragraph = [];
      }
    };
    const flushList = () => {
      if (list) {
        const tag = list.type;
        const items = list.items.map((item) => `<li>${renderInline(item)}</li>`).join('');
        blocks.push(`<${tag}>${items}</${tag}>`);
        list = null;
      }
    };

    for (const rawLine of lines) {
      const line = rawLine.trim();
      const bullet = line.match(/^[-*•]\s+(.+)$/);
      const numbered = line.match(/^\d+[.)]\s+(.+)$/);
      const heading = line.match(/^#{1,6}\s+(.+)$/);

      if (!line) {
        flushParagraph();
        flushList();
      } else if (heading) {
        flushParagraph();
        flushList();
        blocks.push(`<div class="answer-h">${renderInline(heading[1])}</div>`);
      } else if (bullet || numbered) {
        flushParagraph();
        const type = bullet ? 'ul' : 'ol';
        if (list && list.type !== type) flushList();
        if (!list) list = { type, items: [] };
        list.items.push((bullet || numbered)[1]);
      } else {
        flushList();
        paragraph.push(line);
      }
    }
    flushParagraph();
    flushList();
    return blocks.join('');
  }

  function safeUrl(value) {
    const text = String(value ?? '').trim();
    if (!text) return null;
    try {
      const url = new URL(text, window.location.href);
      return ['http:', 'https:'].includes(url.protocol) ? url.href : null;
    } catch {
      return null;
    }
  }

  // ---------- отображение ----------

  function scrollToBottom() {
    chat.scrollTop = chat.scrollHeight;
  }

  function addUserMessage(text) {
    chat.querySelector('.welcome')?.remove();
    const row = document.createElement('div');
    row.className = 'msg msg--user';
    const bubble = document.createElement('div');
    bubble.className = 'bubble';
    bubble.textContent = text;
    row.appendChild(bubble);
    chat.appendChild(row);
    scrollToBottom();
  }

  function addAssistantMessage(text, data) {
    const row = document.createElement('div');
    row.className = 'msg msg--assistant';
    const bubble = document.createElement('div');
    bubble.className = 'bubble';

    const body = document.createElement('div');
    body.className = 'msg__body';
    body.innerHTML = renderMarkdown(text || 'Ответ не получен.');
    bubble.appendChild(body);

    // Поля sql / sql_rows / sql_error намеренно не отображаются в интерфейсе.
    const meta = document.createElement('div');
    meta.className = 'msg__meta';

    const badge = document.createElement('span');
    const route = String(data.route || 'rag');
    badge.className = `badge badge--${['rag', 'sql', 'hybrid'].includes(route) ? route : 'rag'}`;
    badge.textContent = routeLabels[route] || 'Документы';
    if (data.reason) badge.title = data.reason;
    meta.appendChild(badge);

    if (data.no_context) {
      const note = document.createElement('span');
      note.className = 'badge';
      note.textContent = 'Нет данных в источниках';
      meta.appendChild(note);
    }

    const sources = document.createElement('div');
    sources.className = 'sources';
    (data.sources || []).forEach((source, index) => {
      const href = safeUrl(source.url);
      const node = document.createElement(href ? 'a' : 'span');
      const label = source.title || (href ? new URL(href).hostname : 'Источник');
      node.textContent = `${index + 1}. ${label}`;
      if (href) {
        node.href = href;
        node.target = '_blank';
        node.rel = 'noopener noreferrer';
      }
      sources.appendChild(node);
    });
    if (sources.childElementCount) meta.appendChild(sources);

    bubble.appendChild(meta);
    row.appendChild(bubble);
    chat.appendChild(row);
    scrollToBottom();
  }

  function showTyping() {
    const row = document.createElement('div');
    row.className = 'msg msg--assistant';
    row.innerHTML = '<div class="bubble"><div class="typing"><span></span><span></span><span></span></div></div>';
    chat.appendChild(row);
    scrollToBottom();
    return row;
  }

  async function readError(response) {
    try {
      const data = await response.json();
      if (typeof data.detail === 'string') return data.detail;
      if (Array.isArray(data.detail)) {
        return data.detail.map((item) => item.msg || 'неверное поле').join('; ');
      }
    } catch {
      // телом ответа может быть не JSON
    }
    return `Ошибка сервера: ${response.status}`;
  }

  async function ask(question) {
    if (busy || !question.trim()) return;
    busy = true;
    sendButton.disabled = true;
    activeController = new AbortController();
    const timeout = setTimeout(() => activeController.abort(), 120000);

    addUserMessage(question);
    const typing = showTyping();
    input.value = '';
    resizeInput();

    try {
      const response = await fetch('/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question: question.trim() }),
        signal: activeController.signal,
      });
      typing.remove();
      if (!response.ok) {
        throw new Error(await readError(response));
      }
      const data = await response.json();
      addAssistantMessage(data.answer || '', data);
    } catch (error) {
      typing.remove();
      if (error.name === 'AbortError' && activeController === null) return; // нажали «Очистить»
      const message = error.name === 'AbortError'
        ? 'Время ожидания ответа истекло. Попробуйте ещё раз.'
        : error instanceof TypeError
          ? 'Не удалось связаться с бэкендом. Проверьте, что API запущен.'
          : `Ошибка: ${error.message}`;
      addAssistantMessage(message, { route: 'rag' });
    } finally {
      clearTimeout(timeout);
      activeController = null;
      busy = false;
      sendButton.disabled = false;
      input.focus();
    }
  }

  function resizeInput() {
    input.style.height = 'auto';
    input.style.height = `${Math.min(input.scrollHeight, 130)}px`;
  }

  function setStatus(kind, text, title = '') {
    status.className = `status status--${kind}`;
    statusText.textContent = text;
    status.title = title;
  }

  async function checkHealth() {
    setStatus('loading', 'Проверка связи');
    try {
      const response = await fetch('/health');
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      setStatus('ok', 'Сервис доступен', `Чанков в базе: ${data.chunks_in_db}`);
    } catch {
      setStatus('error', 'Нет связи с API');
    }
  }

  // ---------- события ----------

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    ask(input.value);
  });

  input.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      form.requestSubmit();
    }
  });
  input.addEventListener('input', resizeInput);

  clearButton.addEventListener('click', () => {
    if (busy && activeController) {
      activeController.abort();
      activeController = null;
    }
    chat.replaceChildren(welcome.cloneNode(true));
    input.value = '';
    resizeInput();
    input.focus();
  });

  exampleQuestions.forEach((question) => {
    const chip = document.createElement('button');
    chip.type = 'button';
    chip.className = 'chip';
    chip.textContent = question;
    chip.addEventListener('click', () => ask(question));
    examples.appendChild(chip);
  });

  checkHealth();
  resizeInput();
})();
