/* Custom website context menu module rendered inside Lumen overlay */
window.LumenContextMenu = (() => {
  function escHtml(s) {
    return String(s || '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  function render(root, data, theme, send, syncHeight) {
    const I = (name) => window.LumenIcons.get(name, theme);
    const d = data || {};
    const isExt = !d.internal;
    const langLabel = String(d.targetLang || 'ru').toUpperCase();
    const selShort = (d.selectionText || '').trim().slice(0, 22);
    const rows = [];

    // Top compact action bar: Back, Forward, Reload, Translate
    rows.push(`
      <div class="ctx-nav-strip">
        <button class="ctx-nav-btn" data-pctx="back" title="Назад" ${d.canGoBack ? '' : 'disabled'}>${I('back')}</button>
        <button class="ctx-nav-btn" data-pctx="forward" title="Вперёд" ${d.canGoForward ? '' : 'disabled'}>${I('forward')}</button>
        <button class="ctx-nav-btn" data-pctx="reload" title="Обновить">${I('reload')}</button>
        ${isExt ? `<button class="ctx-nav-btn ${d.translated ? 'active' : ''}" data-pctx="${d.translated ? 'translate_restore' : 'translate_page'}" title="${d.translated ? 'Показать оригинал' : 'Перевести страницу'}">${I('translate')}</button>` : ''}
      </div>
    `);

    if (d.hasLink && d.linkUri) {
      rows.push('<div class="menu-sep"></div>');
      rows.push(`<button class="menu-item" data-pctx="open_link_tab"><span class="menu-icon">${I('plus')}</span><span class="menu-label">Открыть ссылку в новой вкладке</span></button>`);
      rows.push(`<button class="menu-item" data-pctx="copy_link"><span class="menu-icon">${I('link')}</span><span class="menu-label">Копировать ссылку</span></button>`);
    }

    if (d.hasMedia) {
      rows.push('<div class="menu-sep"></div>');
      const isVid = d.mediaKind === 'video';
      const saveLabel = isVid ? 'Сохранить кадр как JPG' : 'Сохранить картинку как JPG';
      rows.push(`<button class="menu-item ctx-accent-item" data-pctx="save_media_jpg"><span class="menu-icon">${I(isVid ? 'image' : 'download')}</span><span class="menu-label">${saveLabel}</span><span class="menu-sub">JPG</span></button>`);
      if (isVid) {
        rows.push(`<button class="menu-item" data-pctx="pip_video"><span class="menu-icon">${I('pip')}</span><span class="menu-label">Картинка в картинке</span></button>`);
      }
      if (d.mediaSrc && /^https?:/i.test(d.mediaSrc)) {
        rows.push(`<button class="menu-item" data-pctx="open_media_tab"><span class="menu-icon">${I('image')}</span><span class="menu-label">${isVid ? 'Открыть видео в новой вкладке' : 'Открыть картинку в новой вкладке'}</span></button>`);
        rows.push(`<button class="menu-item" data-pctx="copy_media_url"><span class="menu-icon">${I('copy')}</span><span class="menu-label">Копировать адрес медиа</span></button>`);
      }
    }

    if (d.hasSelection && selShort) {
      rows.push('<div class="menu-sep"></div>');
      rows.push(`<button class="menu-item" data-pctx="copy_text"><span class="menu-icon">${I('copy')}</span><span class="menu-label">Копировать</span><span class="menu-sub">Ctrl+C</span></button>`);
      rows.push(`<button class="menu-item" data-pctx="translate_selection"><span class="menu-icon">${I('translate')}</span><span class="menu-label">Перевести выделение</span></button>`);
      rows.push(`<button class="menu-item" data-pctx="search_selection"><span class="menu-icon">${I('search')}</span><span class="menu-label">Найти «${escHtml(selShort)}${d.selectionText.length > 22 ? '…' : ''}»</span></button>`);
    }

    if (d.isEditable) {
      rows.push('<div class="menu-sep"></div>');
      if (!d.hasSelection) {
        rows.push(`<button class="menu-item" data-pctx="copy_text"><span class="menu-icon">${I('copy')}</span><span class="menu-label">Копировать</span></button>`);
      }
      rows.push(`<button class="menu-item" data-pctx="cut"><span class="menu-icon">${I('unlock')}</span><span class="menu-label">Вырезать</span><span class="menu-sub">Ctrl+X</span></button>`);
      rows.push(`<button class="menu-item" data-pctx="paste"><span class="menu-icon">${I('copy')}</span><span class="menu-label">Вставить</span><span class="menu-sub">Ctrl+V</span></button>`);
      rows.push(`<button class="menu-item" data-pctx="select_all"><span class="menu-icon">${I('menu')}</span><span class="menu-label">Выделить всё</span><span class="menu-sub">Ctrl+A</span></button>`);
    }

    if (isExt) {
      rows.push('<div class="menu-sep"></div>');
      if (d.translated) {
        rows.push(`<button class="menu-item" data-pctx="translate_restore"><span class="menu-icon">${I('translate')}</span><span class="menu-label">Показать оригинал</span></button>`);
      } else {
        rows.push(`<button class="menu-item" data-pctx="translate_page" ${d.translateBlocked ? 'disabled' : ''}><span class="menu-icon">${I('translate')}</span><span class="menu-label">Перевести страницу (${escHtml(langLabel)})</span>${d.translateBlocked ? '<span class="menu-sub">Запрещено</span>' : ''}</button>`);
      }
      if (d.host) {
        rows.push(`<button class="menu-item" data-pctx="translate_toggle_blacklist"><span class="menu-icon">${I('shield')}</span><span class="menu-label">${d.translateBlocked ? `Разрешить перевод (${escHtml(d.host)})` : `Не переводить ${escHtml(d.host)}`}</span></button>`);
      }
    }

    rows.push('<div class="menu-sep"></div>');
    rows.push(`<button class="menu-item" data-pctx="print"><span class="menu-icon">${I('folder')}</span><span class="menu-label">Печать / PDF</span><span class="menu-sub">Ctrl+P</span></button>`);
    if (isExt) {
      rows.push(`<button class="menu-item" data-pctx="unlock_copy"><span class="menu-icon">${I('unlock')}</span><span class="menu-label">Разблокировать копирование</span></button>`);
    }
    rows.push(`<button class="menu-item" data-pctx="devtools"><span class="menu-icon">${I('code')}</span><span class="menu-label">Просмотр кода</span><span class="menu-sub">F12</span></button>`);

    root.innerHTML = `<div class="menu-list ctx-menu-list">${rows.join('')}</div>`;

    root.querySelectorAll('[data-pctx]').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        if (btn.disabled) return;
        send({
          action: 'page_ctx_cmd',
          cmd: btn.dataset.pctx,
          hard: e.shiftKey,
          linkUri: d.linkUri || '',
          selectionText: d.selectionText || '',
          mediaKind: d.mediaKind || '',
          mediaSrc: d.mediaSrc || '',
          clientX: d.clientX,
          clientY: d.clientY,
        });
      });
    });

    syncHeight(2);
  }

  return { render };
})();
