/**
 * 宿主文档访问与状态提示。
 *
 * 由 src/web 模块化源码构建，请勿直接修改 dist/ 产物。
 */

  // 无界面桥接后端的状态提示：优先酒馆 toastr，降级控制台
  function flashStatusHint(text) {
    try {
      const topWin = getSafeTopWin();
      if (topWin && topWin.toastr && typeof topWin.toastr.info === 'function') {
        topWin.toastr.info(text, 'ST-Thief-Book', { timeOut: 2500 });
        return;
      }
    } catch (e) {}
    console.log('[ST-Thief-Book] 💡 ' + text);
  }

  function getSafeTopDoc() {
    try {
      if (window.top && window.top.document && window.top.document.body) {
        return window.top.document;
      }
    } catch (e) {}
    return document;
  }

  function getSafeTopWin() {
    try {
      if (window.top && window.top.location && window.top.location.href) {
        return window.top;
      }
    } catch (e) {}
    return window;
  }


export {
  getSafeTopDoc,
  getSafeTopWin,
  flashStatusHint
};
