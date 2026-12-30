    const addBtn = document.getElementById('addBtn');
    const addMenu = document.getElementById('addMenu');

    // 从资产库选择的资产落到画布：图片 → 图片节点（data.url/preview 直填资产
    // 相对路径，作为参考图参与下游工作流）；视频资产暂无对应素材节点类型
    // （资产库入库白名单现仅图片），提示不支持。
    function addAssetFromLibraryToCanvas(asset) {
      if (!asset || !asset.file_url) return;
      if (asset.asset_type && asset.asset_type !== 'image') {
        showToast(window.t ? (window.t('msg_video_asset_canvas_unsupported') || (typeof window !== 'undefined' && window.t ? window.t("legacy_740697869ea2") : "视频资产暂不支持添加到画布，敬请期待")) : (typeof window !== 'undefined' && window.t ? window.t("legacy_740697869ea2") : "视频资产暂不支持添加到画布，敬请期待"), 'error');
        return;
      }
      const nodeId = createImageNode({ checkCollision: true, data: { name: asset.name || '资产图' } });
      const node = state.nodes.find(n => n.id === nodeId);
      if (node) {
        node.data.url = asset.file_url;
        node.data.preview = asset.file_url;
        const nodeEl = canvasEl.querySelector(`.node[data-node-id="${nodeId}"]`);
        if (nodeEl) {
          const imgEl = nodeEl.querySelector('.image-preview');
          const rowEl = nodeEl.querySelector('.image-preview-row');
          if (imgEl) imgEl.src = asset.file_url;
          if (rowEl) rowEl.style.display = 'flex';
        }
      }
      renderMinimap();
      showToast(window.t ? (window.t('msg_asset_added_to_canvas') || (typeof window !== 'undefined' && window.t ? window.t("legacy_f5bae3ac6146") : "已从资产库添加素材")) : (typeof window !== 'undefined' && window.t ? window.t("legacy_f5bae3ac6146") : "已从资产库添加素材"), 'success');
    }

    // 仅在 server-config 确认允许后为 true；加载中禁止打开反馈弹窗（避免误点绿色按钮弹出二维码）
    let feedbackQrEnabled = false;

    function applyFeedbackBtnState(isMinimized) {
        const wrapper = document.getElementById('feedbackBtnWrapper');
        const feedbackBtn = document.getElementById('feedbackBtn');
        const minimizeBtn = document.getElementById('feedbackMinimizeBtn');
        if (!wrapper || !feedbackBtn) return;

        wrapper.classList.toggle('minimized', !!isMinimized);
        if (minimizeBtn) {
            minimizeBtn.style.display = isMinimized ? 'none' : '';
        }

        feedbackBtn.textContent = isMinimized ? '?' : '意见反馈';
        feedbackBtn.setAttribute('aria-label', isMinimized ? '意见反馈（已最小化）' : '意见反馈');
        feedbackBtn.title = isMinimized ? '意见反馈' : '意见反馈';
    }

    // 最小化意见反馈按钮：变成一个很小的“?”
    function minimizeFeedbackBtn() {
        if (!feedbackQrEnabled) return;
        try {
            localStorage.setItem('feedbackBtnMinimized', 'true');
            localStorage.removeItem('feedbackBtnDeleted');
        } catch (e) {}
        applyFeedbackBtnState(true);
    }

    function restoreFeedbackBtn() {
        try {
            localStorage.setItem('feedbackBtnMinimized', 'false');
            localStorage.removeItem('feedbackBtnDeleted');
        } catch (e) {}
        applyFeedbackBtnState(false);
    }

    function handleFeedbackBtnClick(e) {
        if (e) {
            e.stopPropagation();
            e.preventDefault();
        }
        // 配置未就绪或已关闭时不弹窗（修复加载中点击绿色反馈钮仍出二维码）
        if (!feedbackQrEnabled) return;
        const modal = document.getElementById('feedbackModal');
        if (modal) {
            modal.removeAttribute('hidden');
            modal.classList.add('active');
            modal.setAttribute('aria-hidden', 'false');
        }
    }

    function initFeedbackBtn() {
        // 默认只留问号。旧的 feedbackBtnMinimized=false 是点问号时顺手展开的，不再当作展开偏好。
        try {
            localStorage.setItem('feedbackBtnMinimized', 'true');
            localStorage.removeItem('feedbackBtnDeleted');
        } catch (e) {}
        applyFeedbackBtnState(true);
    }

    function hideFeedbackUi() {
        feedbackQrEnabled = false;
        const wrapper = document.getElementById('feedbackBtnWrapper');
        const modal = document.getElementById('feedbackModal');
        if (wrapper) {
            wrapper.classList.add('hidden');
            wrapper.style.display = 'none';
            wrapper.setAttribute('hidden', 'true');
            wrapper.setAttribute('aria-hidden', 'true');
        }
        if (modal) {
            modal.classList.remove('active');
            modal.style.display = 'none';
            modal.setAttribute('hidden', 'true');
            modal.setAttribute('aria-hidden', 'true');
        }
    }

    function showFeedbackUi() {
        const wrapper = document.getElementById('feedbackBtnWrapper');
        const modal = document.getElementById('feedbackModal');
        if (wrapper) {
            wrapper.classList.remove('hidden');
            wrapper.style.display = '';
            wrapper.removeAttribute('hidden');
            wrapper.setAttribute('aria-hidden', 'false');
        }
        // 弹窗保持关闭，仅允许点击后再打开；去掉 hidden 以便 .active 时可见
        if (modal) {
            modal.style.display = '';
            modal.removeAttribute('hidden');
            modal.classList.remove('active');
            modal.setAttribute('aria-hidden', 'true');
        }
    }

    function applyFeedbackQrImage(url) {
        const img = document.querySelector('#feedbackModal img.feedback-qr-code');
        if (img && url) {
            img.setAttribute('src', url);
        }
    }

    /**
     * 从 server-config 应用意见反馈可见性与二维码 URL。
     * - HTML 默认 hidden，避免加载中误点
     * - show_feedback_qr === false 时保持隐藏
     * - 失败/缺字段回退开启（社区版默认）
     */
    async function applyFeedbackVisibilityFromServer() {
        let enabled = true;
        let qrUrl = '/files/二维码.jpg';
        try {
            const res = await fetch('/api/system/server-config');
            const data = await res.json();
            if (data && data.code === 0 && data.data) {
                if (data.data.show_feedback_qr === false) {
                    enabled = false;
                }
                if (data.data.feedback_qr_url) {
                    qrUrl = data.data.feedback_qr_url;
                }
            }
        } catch (e) {
            /* 默认开启 */
        }
        if (!enabled) {
            hideFeedbackUi();
            return;
        }
        applyFeedbackQrImage(qrUrl);
        showFeedbackUi();
        feedbackQrEnabled = true;
        initFeedbackBtn();
    }

    // 页面加载完成后：先拉配置，再显示/初始化反馈按钮
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', applyFeedbackVisibilityFromServer);
    } else {
        applyFeedbackVisibilityFromServer();
    }

    // 上传配置：统一读 /api/system/server-config 下发的「生效值」
    // （后端 = min(动态配置 upload.max_*_size_mb, 安全硬上限)），与后端实际校验同源。
    // 兜底默认值与后端默认保持一致（图片 10MB / 视频 50MB / 音频 20MB / 时长 30 秒），
    // 仅在接口不可用时生效。
    // character_voice_max_duration（角色参考音频裁剪阈值）不设兜底：未取到配置时不显示裁剪提示。
    let uploadConfig = {
      max_image_size_mb: 10,
      max_video_size_mb: 50,
      max_audio_size_mb: 20,
      max_video_duration_seconds: 30
    };
    // 共享给画布拖放模块（canvas_drop.js）与图片节点（image_node.js）做大小预检
    window.__wfUploadConfig = uploadConfig;

    // 获取上传配置
    async function fetchUploadConfig() {
      try {
        const response = await fetch('/api/system/server-config');
        const result = await response.json();
        const data = result && result.code === 0 ? result.data : null;
        if (data) {
          ['max_image_size_mb', 'max_video_size_mb', 'max_audio_size_mb', 'max_video_duration_seconds', 'character_voice_max_duration']
            .forEach((key) => {
              const value = Number(data[key]);
              if (Number.isFinite(value) && value > 0) uploadConfig[key] = value;
            });
          window.__wfUploadConfig = uploadConfig;
        }
      } catch (error) {
        console.error('获取上传配置失败:', error);
      }
    }

    // 页面加载时获取配置
    fetchUploadConfig();

    // 下载图片辅助函数
    async function downloadImage(imgUrl, fileName) {
      if (!imgUrl) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_16b92f55f19a") : "没有可下载的图片"), 'error');
        return;
      }
      
      try {
        // 如果是 data URL、blob URL 或同源图片，直接下载
        if (imgUrl.startsWith('data:') || imgUrl.startsWith('blob:') || 
            (typeof isSameOriginUrl === 'function' && isSameOriginUrl(imgUrl))) {
          const a = document.createElement('a');
          a.href = imgUrl;
          a.download = fileName || 'image.png';
          a.style.display = 'none';
          document.body.appendChild(a);
          a.click();
          document.body.removeChild(a);
        } else {
          // 跨域图片，使用 fetch+blob 方式下载
          const response = await fetch(typeof proxyImageUrl === 'function' ? proxyImageUrl(imgUrl) : imgUrl);
          const blob = await response.blob();
          const blobUrl = URL.createObjectURL(blob);
          const a = document.createElement('a');
          a.href = blobUrl;
          a.download = fileName || 'image.png';
          a.style.display = 'none';
          document.body.appendChild(a);
          a.click();
          document.body.removeChild(a);
          URL.revokeObjectURL(blobUrl);
        }
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_f9514557d6f6") : "开始下载图片"), 'success');
      } catch (error) {
        console.error('下载图片失败:', error);
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_b4a293822c0f") : "下载图片失败"), 'error');
      }
    }

    addBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      addMenu.classList.toggle('show');
    });

    // 画布在冒泡阶段 preventDefault 滚轮来缩放。菜单打开且高于视口时，滚轮应滚动菜单。
    addMenu.addEventListener('wheel', (e) => {
      e.stopPropagation();
    }, { passive: true });

    document.getElementById('menuAddVideo').addEventListener('click', () => {
      const nodeId = createImageToVideoNode();
      renderMinimap();
      addMenu.classList.remove('show');
      startNodePlacing(nodeId);
    });

    document.getElementById('menuAddVideoNode').addEventListener('click', () => {
      const nodeId = createVideoNode();
      renderMinimap();
      addMenu.classList.remove('show');
      startNodePlacing(nodeId);
    });

    document.getElementById('menuAddAudio').addEventListener('click', () => {
      const nodeId = createAudioNode();
      renderMinimap();
      addMenu.classList.remove('show');
      startNodePlacing(nodeId);
    });

    document.getElementById('menuAddImage').addEventListener('click', () => {
      const nodeId = createImageNode();
      renderMinimap();
      addMenu.classList.remove('show');
      startNodePlacing(nodeId);
    });

    document.getElementById('menuAddPromptReverse').addEventListener('click', () => {
      const nodeId = createPromptReverseNode();
      renderMinimap();
      addMenu.classList.remove('show');
      startNodePlacing(nodeId);
    });

    document.getElementById('menuAddCameraControl').addEventListener('click', () => {
      const nodeId = createCameraControlNode();
      renderMinimap();
      addMenu.classList.remove('show');
      startNodePlacing(nodeId);
    });

    document.getElementById('menuAddPanorama').addEventListener('click', () => {
      const nodeId = createPanoramaNode();
      renderMinimap();
      addMenu.classList.remove('show');
      startNodePlacing(nodeId);
    });

    document.getElementById('menuAddDirectorStage').addEventListener('click', () => {
      const nodeId = createDirectorStageNode();
      renderMinimap();
      addMenu.classList.remove('show');
      startNodePlacing(nodeId);
    });

    document.getElementById('menuAddScript').addEventListener('click', () => {
      const nodeId = createScriptNode();
      renderMinimap();
      addMenu.classList.remove('show');
      startNodePlacing(nodeId);
    });

    document.getElementById('menuAddScriptExtract').addEventListener('click', () => {
      const nodeId = createScriptExtractNode();
      renderMinimap();
      addMenu.classList.remove('show');
      startNodePlacing(nodeId);
    });

    document.getElementById('menuAddCharacter').addEventListener('click', () => {
      openCharacterModal();
      addMenu.classList.remove('show');
    });

    document.getElementById('menuAddLocation').addEventListener('click', () => {
      openLocationModal();
      addMenu.classList.remove('show');
    });

    document.getElementById('menuAddProps').addEventListener('click', () => {
      openPropsModal();
      addMenu.classList.remove('show');
    });

    document.getElementById('menuAddAssetLibrary').addEventListener('click', () => {
      addMenu.classList.remove('show');
      if (!window.AssetLibrary) return;
      // 浏览弹窗自带分组目录/搜索/分页；不限制资产类型（图片/视频均可见）
      window.AssetLibrary.openModal({
        title: window.t ? (window.t('asset_library_entry') || '资产库') : '资产库',
        assetType: 'all',
        onPick: (asset) => addAssetFromLibraryToCanvas(asset),
      });
    });

    document.getElementById('menuAddTextToSpeech').addEventListener('click', () => {
      const nodeId = createTextToSpeechNode();
      renderMinimap();
      addMenu.classList.remove('show');
      startNodePlacing(nodeId);
    });

    document.getElementById('menuAddDialogueGroup').addEventListener('click', () => {
      const nodeId = createDialogueGroupNode();
      renderMinimap();
      addMenu.classList.remove('show');
      startNodePlacing(nodeId);
    });

    document.getElementById('menuAddExtractFrame').addEventListener('click', () => {
      const nodeId = createExtractFrameNode();
      renderMinimap();
      addMenu.classList.remove('show');
      startNodePlacing(nodeId);
    });

    document.getElementById('menuAddVideoWatermark').addEventListener('click', () => {
      const nodeId = createVideoWatermarkNode();
      renderMinimap();
      addMenu.classList.remove('show');
      startNodePlacing(nodeId);
    });

    // 新菜单 key 可能因旧语言包缓存尚未下发；缺 key 时回退到当前语言文案，
    // 不能让 i18n 扫描器把 video_enhance 原始 key 直接显示出来。
    window.updateVideoEnhanceMenuI18n = function () {
      const labelEl = document.getElementById('menuAddVideoEnhanceText');
      if (!labelEl) return;
      const translated = typeof window.t === 'function' ? window.t('video_enhance') : '';
      if (translated && translated !== 'video_enhance') {
        labelEl.textContent = translated;
        return;
      }
      const locale = window.ZJTi18n && typeof window.ZJTi18n.getLocale === 'function'
        ? window.ZJTi18n.getLocale()
        : 'zh-CN';
      labelEl.textContent = String(locale).startsWith('zh') ? '视频高清修复' : 'Video Enhancement';
    };
    window.updateVideoEnhanceMenuI18n();
    if (window.ZJTi18n && typeof window.ZJTi18n.on === 'function') {
      window.ZJTi18n.on('locale-changed', window.updateVideoEnhanceMenuI18n);
    }

    document.getElementById('menuAddVideoEnhance').addEventListener('click', () => {
      const nodeId = createVideoEnhanceNode();
      renderMinimap();
      addMenu.classList.remove('show');
      startNodePlacing(nodeId);
    });

    document.getElementById('menuAddVideoEdit').addEventListener('click', () => {
      const nodeId = createVideoEditNode();
      renderMinimap();
      addMenu.classList.remove('show');
      startNodePlacing(nodeId);
    });

    document.getElementById('menuAddText').addEventListener('click', () => {
      const nodeId = createTextNode();
      renderMinimap();
      addMenu.classList.remove('show');
      startNodePlacing(nodeId);
    });

    document.getElementById('menuAddDigitalHuman').addEventListener('click', () => {
      const nodeId = createDigitalHumanNode();
      renderMinimap();
      addMenu.classList.remove('show');
      startNodePlacing(nodeId);
    });

    // 新建空分组框（拖动节点进框即成为成员）
    document.getElementById('menuAddGroup').addEventListener('click', () => {
      if(typeof createEmptyGroup === 'function'){
        createEmptyGroup();
      }
      addMenu.classList.remove('show');
    });

    // 点击其他地方关闭菜单
    document.addEventListener('click', (e) => {
      if(!e.target.closest('#addBtnContainer')){
        addMenu.classList.remove('show');
      }
    });

    ratioSelectEl.addEventListener('change', () => {
      state.ratio = ratioSelectEl.value;
      if (typeof window.ttRefreshTimelinePreviewSize === 'function') {
        window.ttRefreshTimelinePreviewSize();
      }
    });

    // 键盘上的 Ctrl/Cmd 是否真正按住。滚轮事件上的 ctrlKey 不可靠：
    // 触控板捏合会被浏览器伪造成 ctrlKey=true，但不会有对应的 keydown。
    let wheelModifierHeld = false;

    // Ctrl键检测：进入/退出选择模式
    window.addEventListener('keydown', (e) => {
      if(e.key === 'Control' || e.key === 'Meta'){
        wheelModifierHeld = true;
        state.selectionMode = true;
        canvasContainer.style.cursor = 'crosshair';
      }
    });

    window.addEventListener('keyup', (e) => {
      if(e.key === 'Control' || e.key === 'Meta'){
        // keyup 时已松开的那个键不会留在 ctrlKey/metaKey 上；另一个仍按着则继续算按住
        wheelModifierHeld = e.ctrlKey || e.metaKey;
        state.selectionMode = false;
        canvasContainer.style.cursor = 'grab';
      }
    });

    // 失去焦点时重置选择模式
    window.addEventListener('blur', () => {
      wheelModifierHeld = false;
      state.selectionMode = false;
      canvasContainer.style.cursor = 'grab';
    });

    // 在拖动/平移/选择期间全局阻止文本选中
    document.addEventListener('selectstart', (e) => {
      if(state.panning || state.placing || state.selecting || state.connecting || state.drag || state.groupResize){
        e.preventDefault();
      }
    });

    canvasContainer.addEventListener('mousedown', (e) => {
      if(e.target === canvasEl || e.target === canvasContainer || e.target === canvasWorld || e.target.closest('#connectionsSvg')){
        // 选择模式：开始绘制选择框
        if(state.selectionMode){
          const containerRect = canvasContainer.getBoundingClientRect();
          const startX = (e.clientX - containerRect.left - state.panX) / state.zoom;
          const startY = (e.clientY - containerRect.top - state.panY) / state.zoom;
          
          state.selecting = {
            startX: startX,
            startY: startY,
            currentX: startX,
            currentY: startY
          };
          
          // 创建选择框元素
          const selectionBox = document.createElement('div');
          selectionBox.id = 'selectionBox';
          selectionBox.className = 'selection-box';
          canvasEl.appendChild(selectionBox);
          
          return;
        }
        
        clearSelection();
        state.selectedConnId = null;
        state.selectedImgConnId = null;
        hideConnDeleteBtn();
        renderAllConnections();
        // 开始平移画布
        state.panning = {
          startX: e.clientX,
          startY: e.clientY,
          origPanX: state.panX,
          origPanY: state.panY,
        };
        canvasContainer.classList.add('panning');
      }
    });

    // 删除按钮点击事件
    connDeleteBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      deleteSelectedConnection();
    });

    // Ctrl+Z 撤销
    window.addEventListener('keydown', (e) => {
      const isCtrl = e.ctrlKey || e.metaKey;
      if(!isCtrl) return;
      if(document.activeElement && (document.activeElement.tagName === 'INPUT' || document.activeElement.tagName === 'TEXTAREA' || document.activeElement.isContentEditable)) return;
      if(e.key.toLowerCase() === 'z'){
        // 涂鸦编辑弹窗打开时由弹窗自己处理撤销/重做
        if(window.imageDoodleEditor && typeof window.imageDoodleEditor.isOpen === 'function' && window.imageDoodleEditor.isOpen()){
          return;
        }
        e.preventDefault();
        undoWorkflowChange();
      }
    });

    // 键盘删除连接线、时间轴片段和批量删除节点
    window.addEventListener('keydown', (e) => {
      if(e.key === 'Delete' || e.key === 'Backspace'){
        // 不在输入框内时才响应
        if(document.activeElement && (document.activeElement.tagName === 'INPUT' || document.activeElement.tagName === 'TEXTAREA')) return;
        // 涂鸦编辑弹窗打开时 Delete/Backspace 由弹窗处理（删除选中涂鸦元素），避免误删工作流节点
        if(window.imageDoodleEditor && typeof window.imageDoodleEditor.isOpen === 'function' && window.imageDoodleEditor.isOpen()){
          return;
        }
        // 导演台打开时节点仍留在 selectedNodeIds。这里再挡一层：
        // 编辑器监听若未拦住，确认删除会拆掉节点且不走 close()，录制和 WebGL 泄漏。
        var directorOverlay = document.getElementById('directorStageOverlay');
        if(directorOverlay && directorOverlay.classList.contains('show')){
          return;
        }

        if(deleteSelectedConnection()){
          e.preventDefault();
        } else if(state.selectedGroupId != null && typeof dissolveGroup === 'function'){
          // Delete 作用于选中的分组框：解散分组（保留节点）
          e.preventDefault();
          dissolveGroup(state.selectedGroupId);
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_74ea642fc4c8") : "已解散分组（节点已保留）"), 'info');
        } else if(state.timeline.selectedClipIds && state.timeline.selectedClipIds.length > 0){
          // v2 多轨时间轴多选删除（进垃圾桶，见 timeline_tracks.js）
          e.preventDefault();
          if(typeof ttDeleteSelectedClips === 'function'){
            ttDeleteSelectedClips();
          } else {
            state.timeline.selectedClipIds = [];
          }
        } else if(state.timeline.selectedClipId !== null){
          e.preventDefault();
          removeFromTimeline(state.timeline.selectedClipId);
          state.timeline.selectedClipId = null;
        } else if(state.selectedNodeIds.length > 0){
          e.preventDefault();
          // 批量删除节点
          const nodesToDelete = [...state.selectedNodeIds];
          if(confirm((typeof window !== 'undefined' && window.t ? window.t("legacy_f545620cfceb", { value0: nodesToDelete.length }) : `确定要删除选中的 ${nodesToDelete.length} 个节点吗？`))){
            nodesToDelete.forEach(nodeId => {
              removeNode(nodeId);
            });
            clearSelection();
          }
        }
      }
    });

    // 劫持浏览器缩放快捷键（Ctrl+/Ctrl- / Ctrl=）
    window.addEventListener('keydown', (e) => {
      const isCtrl = e.ctrlKey || e.metaKey;
      if(!isCtrl) return;
      // 不在输入框内时才响应
      if(document.activeElement && (document.activeElement.tagName === 'INPUT' || document.activeElement.tagName === 'TEXTAREA')) return;

      if(e.key === '+' || e.key === '=' ){
        e.preventDefault();
        zoomIn();
      } else if(e.key === '-'){
        e.preventDefault();
        zoomOut();
      }
    });

    // 复制/粘贴/再制/编组快捷键
    window.addEventListener('keydown', (e) => {
      const isCtrl = e.ctrlKey || e.metaKey;
      if(!isCtrl) return;
      // 不在输入框/可编辑区域内时才响应（保证输入框内 Ctrl+C/V 仍是原生文本复制粘贴）
      if(document.activeElement && (document.activeElement.tagName === 'INPUT' || document.activeElement.tagName === 'TEXTAREA' || document.activeElement.isContentEditable)) return;
      // 涂鸦编辑弹窗打开时由弹窗自行处理
      if(window.imageDoodleEditor && typeof window.imageDoodleEditor.isOpen === 'function' && window.imageDoodleEditor.isOpen()){
        return;
      }

      const key = e.key.toLowerCase();
      if(key === 'c'){
        if(typeof copySelectedNodes === 'function' && copySelectedNodes()){
          e.preventDefault();
        }
      } else if(key === 'v'){
        if(typeof pasteClipboard === 'function'){
          e.preventDefault();
          pasteClipboard();
        }
      } else if(key === 'd'){
        if(typeof duplicateSelectedNodes === 'function'){
          e.preventDefault();
          duplicateSelectedNodes();
        }
      } else if(key === 'g'){
        e.preventDefault();
        if(e.shiftKey){
          if(typeof ungroupSelection === 'function') ungroupSelection();
        } else if(typeof groupSelectedNodes === 'function'){
          groupSelectedNodes();
        }
      }
    });

    // 区分键盘上真正按住的 Ctrl/Cmd，和浏览器伪造的触控板捏合。
    // modifierHeld 只认键盘 keydown，不认滚轮事件上的 ctrlKey。
    // 返回 'pinch-zoom'（调用方始终缩放）或 'modifier'（按当前滚轮模式决定缩放还是上下平移）。
    // 页面缩放 110% 时，鼠标一格会变成 120/1.1，不能因此当成捏合。
    function ctrlWheelAction(e, modifierHeld){
      if(modifierHeld) return 'modifier';
      if(e.deltaMode === 0 && typeof e.deltaY === 'number' && !Number.isInteger(e.deltaY)) return 'pinch-zoom';
      return 'modifier';
    }

    // mode 为 'zoom'：普通滚轮缩放，Ctrl+滚轮上下平移。
    // 其他值（默认 'pan'）：普通滚轮上下平移，Ctrl+滚轮缩放。
    // Shift+滚轮始终左右平移。捏合始终缩放。
    function canvasWheelGesture(e, modifierHeld, mode){
      var plainZooms = mode === 'zoom';
      var isCtrl = !!(e.ctrlKey || e.metaKey);
      if(e.shiftKey && !isCtrl) return 'pan-x';
      if(isCtrl){
        if(ctrlWheelAction(e, modifierHeld) === 'pinch-zoom') return 'zoom';
        return plainZooms ? 'pan-y' : 'zoom';
      }
      return plainZooms ? 'zoom' : 'pan-y';
    }

    // 归一化滚轮增量：行/页模式换算为像素，保证不同设备平移速度一致
    function normalizeWheelDelta(e, delta){
      if(e.deltaMode === 1) return delta * 16;
      if(e.deltaMode === 2) return delta * 100;
      return delta;
    }

    // 滚轮平移画布（屏幕像素）：方向与浏览器滚动直觉一致（下滚=查看下方/右侧内容）
    // 边界约束与鼠标拖拽平移一致（panX/panY 不超过 0）
    function panCanvasByWheel(dx, dy){
      state.panX = Math.min(0, state.panX + dx);
      state.panY = Math.min(0, state.panY + dy);
      applyTransform();
      updateSelectedConnDeleteBtnPos();
      if(typeof scheduleMinimapRender === 'function') scheduleMinimapRender();
    }

    // 画布滚轮。模式来自快捷键弹窗：默认普通滚轮上下平移、Ctrl+滚轮缩放；
    // 点「滚轮缩放画布」后对调。Shift+滚轮始终左右平移。捏合始终缩放。
    canvasContainer.addEventListener('wheel', (e) => {
      const isCtrl = e.ctrlKey || e.metaKey;
      // ctrl + wheel：浏览器默认会缩放页面，必须阻止
      if(isCtrl){
        e.preventDefault();
      }
      const mode = (typeof window.getCanvasWheelMode === 'function') ? window.getCanvasWheelMode() : 'pan';
      const gesture = canvasWheelGesture(e, wheelModifierHeld, mode);
      e.preventDefault();
      if(gesture === 'pan-x'){
        // Chrome 按住 Shift 时会把滚轮转换成水平滚动（deltaX 有值、deltaY 为 0）
        const delta = e.deltaX !== 0 ? e.deltaX : e.deltaY;
        if(delta !== 0) panCanvasByWheel(-normalizeWheelDelta(e, delta), 0);
        return;
      }
      if(gesture === 'pan-y'){
        const delta = e.deltaY !== 0 ? e.deltaY : e.deltaX;
        if(delta !== 0) panCanvasByWheel(0, -normalizeWheelDelta(e, delta));
        return;
      }
      const delta = e.deltaY !== 0 ? e.deltaY : e.deltaX;
      if(delta < 0) zoomIn();
      else if(delta > 0) zoomOut();
    }, { passive: false });

    // 放置模式：点击画布放下节点（capture阶段优先处理）
    window.addEventListener('mousedown', (e) => {
      if(!state.placing) return;
      // 点击添加菜单区域不处理
      if(e.target.closest('#addBtnContainer')) return;
      finalizeNodePlacing();
      e.stopPropagation();
      e.preventDefault();
    }, true);

    window.addEventListener('mousemove', (e) => {
      // 记录最近鼠标所在画布坐标（供粘贴/再制定位锚点）
      {
        const containerRect = canvasContainer.getBoundingClientRect();
        state.lastMouseWorldPos = {
          x: (e.clientX - containerRect.left - state.panX) / state.zoom,
          y: (e.clientY - containerRect.top - state.panY) / state.zoom
        };
      }
      // 放置新节点跟随鼠标
      if(state.placing){
        const containerRect = canvasContainer.getBoundingClientRect();
        const canvasX = (e.clientX - containerRect.left - state.panX) / state.zoom;
        const canvasY = (e.clientY - containerRect.top - state.panY) / state.zoom;
        const n = state.nodes.find(x => x.id === state.placing.nodeId);
        if(n){
          const el = canvasEl.querySelector(`.node[data-node-id="${n.id}"]`);
          const halfW = el ? el.offsetWidth / 2 : 150;
          const halfH = 20;
          n.x = Math.max(20, canvasX - halfW);
          n.y = Math.max(MIN_NODE_Y, canvasY - halfH);
          if(el){
            el.style.left = n.x + 'px';
            el.style.top = n.y + 'px';
            // 首次移动时显示节点
            if(!state.placing.visible){
              el.style.visibility = '';
              state.placing.visible = true;
            }
          }
        }
        // 性能优化：rAF 合帧渲染，同一帧内多次 mousemove 只重画一次
        scheduleConnectionsRender({ skipSizeUpdate: true });
        return;
      }
      // 绘制选择框
      if(state.selecting){
        const containerRect = canvasContainer.getBoundingClientRect();
        const currentX = (e.clientX - containerRect.left - state.panX) / state.zoom;
        const currentY = (e.clientY - containerRect.top - state.panY) / state.zoom;
        
        state.selecting.currentX = currentX;
        state.selecting.currentY = currentY;
        
        const selectionBox = document.getElementById('selectionBox');
        if(selectionBox){
          const left = Math.min(state.selecting.startX, currentX);
          const top = Math.min(state.selecting.startY, currentY);
          const width = Math.abs(currentX - state.selecting.startX);
          const height = Math.abs(currentY - state.selecting.startY);
          
          selectionBox.style.left = left + 'px';
          selectionBox.style.top = top + 'px';
          selectionBox.style.width = width + 'px';
          selectionBox.style.height = height + 'px';
        }
        return;
      }
      
      // 平移画布
      if(state.panning){
        const zoom = state.zoom || 1;
        const dx = (e.clientX - state.panning.startX) / zoom;
        const dy = (e.clientY - state.panning.startY) / zoom;
        state.panX = Math.min(0, state.panning.origPanX + dx * zoom);
        state.panY = Math.min(0, state.panning.origPanY + dy * zoom);
        applyTransform();
        // 性能优化：平移时连线随 canvasWorld 的 CSS transform 整体移动（世界坐标不变），无需重画；
        // 仅需重新定位挂在屏幕坐标系上的删除按钮
        updateSelectedConnDeleteBtnPos();
      }
      // 拖动节点（支持批量拖动 / 分组整体拖动）
      if(state.drag){
        const zoom = state.zoom || 1;
        const dx = (e.clientX - state.drag.startX) / zoom;
        const dy = (e.clientY - state.drag.startY) / zoom;

        // 分组整体拖动：按标题栏记录的成员初始位置平移（不经过选中集）
        if(state.drag.groupId){
          Object.keys(state.drag.nodePositions).forEach(key => {
            const nodeId = Number(key);
            const n = state.nodes.find(x => x.id === nodeId);
            if(!n) return;
            const origPos = state.drag.nodePositions[nodeId];
            if(!origPos) return;
            n.x = Math.max(20, origPos.x + dx);
            n.y = Math.max(MIN_NODE_Y, origPos.y + dy);
            const el = canvasEl.querySelector(`.node[data-node-id="${n.id}"]`);
            if(el){
              el.style.left = n.x + 'px';
              el.style.top = n.y + 'px';
            }
          });
        } else if(state.selectedNodeIds.includes(state.drag.nodeId)){
          // 如果拖动的节点在选中列表中，批量移动所有选中的节点
          state.selectedNodeIds.forEach(nodeId => {
            const n = state.nodes.find(x => x.id === nodeId);
            if(!n) return;
            const origPos = state.drag.nodePositions[nodeId];
            if(!origPos) return;
            n.x = Math.max(20, origPos.x + dx);
            n.y = Math.max(MIN_NODE_Y, origPos.y + dy);
            const el = canvasEl.querySelector(`.node[data-node-id="${n.id}"]`);
            if(el){
              el.style.left = n.x + 'px';
              el.style.top = n.y + 'px';
            }
          });
        } else {
          // 单个节点拖动
          const n = state.nodes.find(x => x.id === state.drag.nodeId);
          if(!n) return;
          n.x = Math.max(20, state.drag.origX + dx);
          n.y = Math.max(MIN_NODE_Y, state.drag.origY + dy);
          const el = canvasEl.querySelector(`.node[data-node-id="${n.id}"]`);
          if(el){
            el.style.left = n.x + 'px';
            el.style.top = n.y + 'px';
          }
        }
        state.drag.moved = true;
        // 组框跟随成员实时移动
        if(typeof updateGroupFramesDuringDrag === 'function'){
          updateGroupFramesDuringDrag(state.drag, dx, dy);
        }
        // 性能优化：rAF 合帧渲染 + 拖拽期间跳过画布尺寸重算（mouseup 时统一补偿）
        scheduleConnectionsRender({ skipSizeUpdate: true });
      }
      // 拖拽创建连接线时显示虚线预览
      if(state.connecting){
        const fromNode = state.nodes.find(n => n.id === state.connecting.fromId);
        const draggingVoice = state.connecting.fromPort === 'voice';
        // 角色音频条目输出口拖线：只吸附音频类输入口，不参与图片/视频吸附
        const draggingCharAudio = state.connecting.fromPort === 'char_audio' && !!state.connecting.audioId;
        const fromPos = getOutputPortPos(state.connecting.fromId);
        const containerRect = canvasContainer.getBoundingClientRect();
        const toX = (e.clientX - containerRect.left - state.panX) / state.zoom;
        const toY = (e.clientY - containerRect.top - state.panY) / state.zoom;
        let nearestPort = null;
        let nearestImgPort = null;
        let nearestDist = 50;
        
        // 如果从图片节点拖拽，查找所有注册的图片输入端口
        let nearestFirstFramePort = null;
        if(fromNode && fromNode.type === 'image'){
          // 通过注册表自动查找所有可接受图片节点的端口（image_to_video、digital_human 等）
          const registryPort = findNearestConnectablePort(toX, toY, 'image', 50);
          if(registryPort){
            nearestImgPort = { nodeId: registryPort.nodeId, portType: registryPort.portType, x: registryPort.x, y: registryPort.y };
          }
          
          // 分镜首帧/尾帧都在范围内时，吸附更近的那个
          let nearestShotFrameDist = 50;
          for(const node of state.nodes){
            if(node.type !== 'shot_frame') continue;
            const toEl = canvasEl.querySelector(`.node[data-node-id="${node.id}"]`);
            if(!toEl) continue;
            const shotPorts = [
              { kind: 'first', el: toEl.querySelector('.first-frame-port') },
              { kind: 'last', el: toEl.querySelector('.last-frame-port') }
            ];
            for(const shotPort of shotPorts){
              if(!shotPort.el) continue;
              if(shotPort.kind === 'last' && (shotPort.el.classList.contains('disabled') || shotPort.el.offsetParent === null)) continue;
              const { dist, x: portX, y: portY } = getPortDistance(shotPort.el, toX, toY);
              if(dist < nearestShotFrameDist){
                nearestShotFrameDist = dist;
                nearestFirstFramePort = { kind: shotPort.kind, nodeId: node.id, x: portX, y: portY };
              }
            }
          }
        }

        
        // 如果从角色/场景/道具节点拖拽：优先吸附生视频图片口，其次图片节点参考口
        // 角色音色输出口/音频输出口不参与图片吸附
        let nearestRefPort = null;
        if(fromNode && !draggingVoice && !draggingCharAudio && (fromNode.type === 'character' || fromNode.type === 'location' || fromNode.type === 'props')){
          const registryPort = findNearestConnectablePort(toX, toY, fromNode.type, 50);
          let nearestRefDist = 50;
          if(registryPort){
            nearestRefDist = registryPort.dist;
            nearestImgPort = { nodeId: registryPort.nodeId, portType: registryPort.portType, x: registryPort.x, y: registryPort.y };
          }
          for(const node of state.nodes){
            if(node.type !== 'image') continue;
            const toEl = canvasEl.querySelector(`.node[data-node-id="${node.id}"]`);
            if(!toEl) continue;
            const portEl = toEl.querySelector('.port.reference');
            if(!portEl) continue;
            const { dist, x: portX, y: portY } = getPortDistance(portEl, toX, toY);
            if(dist < nearestRefDist){
              nearestRefDist = dist;
              nearestRefPort = { nodeId: node.id, x: portX, y: portY };
              nearestImgPort = null;
            }
          }
        }

        // 如果从图生视频节点拖拽，查找视频节点输入端口
        // 如果从剧本节点拖拽，查找分镜组节点输入端口
        // 如果从角色节点拖拽，查找视频节点输入端口
        if(fromNode && !draggingVoice && !draggingCharAudio && (fromNode.type === 'image_to_video' || fromNode.type === 'video_watermark' || fromNode.type === 'video_enhance' || fromNode.type === 'script' || fromNode.type === 'character')){
          let nearestDist = 50;
          const targetType = fromNode.type === 'script' ? 'shot_group' : 'video';
          for(const targetNode of state.nodes){
            if(targetNode.type !== targetType) continue;
            const toEl = canvasEl.querySelector(`.node[data-node-id="${targetNode.id}"]`);
            if(!toEl) continue;
            const portEl = toEl.querySelector('.port.input');
            if(!portEl) continue;
            const { dist, x: portX, y: portY } = getPortDistance(portEl, toX, toY);
            if(dist < nearestDist){
              nearestDist = dist;
              nearestPort = { nodeId: targetNode.id, x: portX, y: portY };
            }
          }
        }
        
        // 如果从视频节点拖拽，查找对话组节点和图生视频节点的视频输入端口
        let nearestVideoInputPort = null;
        let nearestVideoRefPort = null;
        if(fromNode && fromNode.type === 'video'){
          let nearestVideoDist = 50;
          let nearestVideoRefDist = 50;
          const registryVideoPort = typeof findNearestConnectablePort === 'function'
            ? findNearestConnectablePort(toX, toY, 'video', 50)
            : null;
          for(const node of state.nodes){
            const toEl = canvasEl.querySelector(`.node[data-node-id="${node.id}"]`);
            if(!toEl) continue;
            // 对话组节点的视频输入端口
            if(node.type === 'dialogue_group'){
              const portEl = toEl.querySelector('.port.video-input-port');
              if(portEl && !portEl.classList.contains('disabled')){
                const rect = portEl.getBoundingClientRect();
                const portX = (rect.left + rect.width/2 - containerRect.left - state.panX) / state.zoom;
                const portY = (rect.top + rect.height/2 - containerRect.top - state.panY) / state.zoom;
                const dist = Math.sqrt(Math.pow(toX - portX, 2) + Math.pow(toY - portY, 2));
                if(dist < nearestVideoDist){
                  nearestVideoDist = dist;
                  nearestVideoInputPort = { nodeId: node.id, x: portX, y: portY };
                }
              }
            }
            // 图生视频节点的视频参考端口
            if(node.type === 'image_to_video'){
              const portEl = toEl.querySelector('.video-ref-input-port');
              if(portEl){
                const rect = portEl.getBoundingClientRect();
                const portX = (rect.left + rect.width/2 - containerRect.left - state.panX) / state.zoom;
                const portY = (rect.top + rect.height/2 - containerRect.top - state.panY) / state.zoom;
                const dist = Math.sqrt(Math.pow(toX - portX, 2) + Math.pow(toY - portY, 2));
                if(dist < nearestVideoRefDist){
                  nearestVideoRefDist = dist;
                  nearestVideoRefPort = { nodeId: node.id, x: portX, y: portY };
                }
              }
            }
          }
          // 去水印等注册视频入口、对话组、图生视频参考口只吸附最近的一个
          var videoSnapCandidates = [];
          if(registryVideoPort) videoSnapCandidates.push({ kind: 'registered', dist: registryVideoPort.dist });
          if(nearestVideoInputPort) videoSnapCandidates.push({ kind: 'dialogue', dist: nearestVideoDist });
          if(nearestVideoRefPort) videoSnapCandidates.push({ kind: 'ref', dist: nearestVideoRefDist });
          videoSnapCandidates.sort(function(a, b){ return a.dist - b.dist; });
          var videoSnapWinner = videoSnapCandidates.length ? videoSnapCandidates[0].kind : null;
          if(videoSnapWinner !== 'dialogue') nearestVideoInputPort = null;
          if(videoSnapWinner !== 'ref') nearestVideoRefPort = null;
          if(videoSnapWinner === 'registered'){
            nearestPort = { nodeId: registryVideoPort.nodeId, x: registryVideoPort.x, y: registryVideoPort.y };
          }
        }

        // 音频节点、角色音色输出口或角色音频输出口：吸附文字转语音音色口，以及其它接受 audio 的输入口
        let nearestAudioInputPort = null;
        if(draggingVoice || draggingCharAudio || (fromNode && fromNode.type === 'audio')){
          let registryAudioPort = null;
          if(draggingVoice && fromNode && fromNode.type === 'character'){
            // 角色原音色口同时可连 TTS 音色输入与生视频参考音频，吸附更近的一端
            const ttsPort = findNearestConnectablePort(toX, toY, 'voice', 50);
            const videoAudioPort = findNearestConnectablePort(toX, toY, 'char_default_voice', 50);
            if(ttsPort && videoAudioPort){
              registryAudioPort = videoAudioPort.dist < ttsPort.dist ? videoAudioPort : ttsPort;
            } else {
              registryAudioPort = videoAudioPort || ttsPort;
            }
          } else {
            const dragAudioFromType = draggingVoice ? 'voice' : (draggingCharAudio ? 'char_audio' : 'audio');
            registryAudioPort = findNearestConnectablePort(toX, toY, dragAudioFromType, 50);
          }
          if(registryAudioPort){
            nearestAudioInputPort = {
              nodeId: registryAudioPort.nodeId,
              portType: registryAudioPort.portType,
              x: registryAudioPort.x,
              y: registryAudioPort.y
            };
          }
        }
        
        // 更新图片端口高亮状态
        for(const portEl of canvasEl.querySelectorAll('.start-image-port, .end-image-port, .ref-image-input-port, .panorama-source-port')){
          const nodeEl = portEl.closest('.node');
          const nodeId = nodeEl ? Number(nodeEl.dataset.nodeId) : null;
          let portType;
          if(portEl.classList.contains('start-image-port')) portType = 'start';
          else if(portEl.classList.contains('end-image-port')) portType = 'end';
          else if(portEl.classList.contains('panorama-source-port')) portType = 'panorama-source';
          else portType = 'ref-image';
          const isNearest = nearestImgPort && nearestImgPort.nodeId === nodeId && nearestImgPort.portType === portType;
          portEl.classList.toggle('can-connect', isNearest);
        }

        // 更新视频输入端口高亮状态
        for(const portEl of canvasEl.querySelectorAll('.port.input')){
          const nodeEl = portEl.closest('.node');
          const nodeId = nodeEl ? Number(nodeEl.dataset.nodeId) : null;
          const isNearest = nearestPort && nearestPort.nodeId === nodeId;
          portEl.classList.toggle('can-connect', isNearest);
        }
        
        // 更新首帧/尾帧端口高亮状态（只高亮更近的那一个）
        for(const portEl of canvasEl.querySelectorAll('.first-frame-port')){
          const nodeEl = portEl.closest('.node');
          const nodeId = nodeEl ? Number(nodeEl.dataset.nodeId) : null;
          const isNearest = nearestFirstFramePort && nearestFirstFramePort.kind === 'first' && nearestFirstFramePort.nodeId === nodeId;
          portEl.classList.toggle('can-connect', isNearest);
        }
        for(const portEl of canvasEl.querySelectorAll('.last-frame-port')){
          const nodeEl = portEl.closest('.node');
          const nodeId = nodeEl ? Number(nodeEl.dataset.nodeId) : null;
          const isNearest = nearestFirstFramePort && nearestFirstFramePort.kind === 'last' && nearestFirstFramePort.nodeId === nodeId;
          portEl.classList.toggle('can-connect', isNearest);
        }
        
        // 更新视频输入端口高亮状态
        for(const portEl of canvasEl.querySelectorAll('.port.video-input-port')){
          const nodeEl = portEl.closest('.node');
          const nodeId = nodeEl ? Number(nodeEl.dataset.nodeId) : null;
          const isNearest = nearestVideoInputPort && nearestVideoInputPort.nodeId === nodeId;
          portEl.classList.toggle('can-connect', isNearest);
        }

        // 更新视频参考输入端口高亮状态（图生视频节点）
        for(const portEl of canvasEl.querySelectorAll('.video-ref-input-port')){
          const nodeEl = portEl.closest('.node');
          const nodeId = nodeEl ? Number(nodeEl.dataset.nodeId) : null;
          const isNearest = nearestVideoRefPort && nearestVideoRefPort.nodeId === nodeId;
          portEl.classList.toggle('can-connect', isNearest);
        }

        // 更新音频输入端口高亮状态（图生视频节点）
        for(const portEl of canvasEl.querySelectorAll('.audio-input-port')){
          const nodeEl = portEl.closest('.node');
          const nodeId = nodeEl ? Number(nodeEl.dataset.nodeId) : null;
          const isNearest = nearestAudioInputPort && nearestAudioInputPort.portType !== 'voice' && nearestAudioInputPort.nodeId === nodeId;
          portEl.classList.toggle('can-connect', isNearest);
        }
        for(const portEl of canvasEl.querySelectorAll('.voice-input-port')){
          const nodeEl = portEl.closest('.node');
          const nodeId = nodeEl ? Number(nodeEl.dataset.nodeId) : null;
          const isNearest = nearestAudioInputPort && nearestAudioInputPort.portType === 'voice' && nearestAudioInputPort.nodeId === nodeId;
          portEl.classList.toggle('can-connect', isNearest);
        }
        
        // 更新参考端口高亮状态（角色/场景/道具拖拽时）
        for(const portEl of canvasEl.querySelectorAll('.port.reference')){
          const nodeEl = portEl.closest('.node');
          const nodeId = nodeEl ? Number(nodeEl.dataset.nodeId) : null;
          const isNearest = nearestRefPort && nearestRefPort.nodeId === nodeId;
          portEl.classList.toggle('can-connect', isNearest);
        }
        
        // 如果找到最近端口，虚线吸附到该端口
        let targetX = toX, targetY = toY;
        if(nearestImgPort){
          targetX = nearestImgPort.x;
          targetY = nearestImgPort.y;
        }
        if(nearestPort){
          targetX = nearestPort.x;
          targetY = nearestPort.y;
        }
        if(nearestFirstFramePort){
          targetX = nearestFirstFramePort.x;
          targetY = nearestFirstFramePort.y;
        }
        if(nearestVideoInputPort){
          targetX = nearestVideoInputPort.x;
          targetY = nearestVideoInputPort.y;
        }
        if(nearestVideoRefPort){
          targetX = nearestVideoRefPort.x;
          targetY = nearestVideoRefPort.y;
        }
        if(nearestAudioInputPort){
          targetX = nearestAudioInputPort.x;
          targetY = nearestAudioInputPort.y;
        }
        if(nearestRefPort){
          targetX = nearestRefPort.x;
          targetY = nearestRefPort.y;
        }
        
        // 性能优化：拉线过程中节点未移动、连线端点不变，只有虚线预览需要更新；
        // 用常驻 path 只改 d 属性，替代原先每帧全删全建连线的做法
        updateTempConnLine({
          fromX: fromPos.x,
          fromY: fromPos.y,
          toX: targetX,
          toY: targetY
        });
      }
    });

    window.addEventListener('mouseup', (e) => {
      // 完成选择框绘制
      if(state.selecting){
        const selectionBox = document.getElementById('selectionBox');
        if(selectionBox){
          const left = Math.min(state.selecting.startX, state.selecting.currentX);
          const top = Math.min(state.selecting.startY, state.selecting.currentY);
          const right = Math.max(state.selecting.startX, state.selecting.currentX);
          const bottom = Math.max(state.selecting.startY, state.selecting.currentY);
          
          // 查找选择框内的节点
          const selectedIds = [];
          for(const node of state.nodes){
            const nodeEl = canvasEl.querySelector(`.node[data-node-id="${node.id}"]`);
            if(!nodeEl) continue;
            
            const nodeRight = node.x + nodeEl.offsetWidth;
            const nodeBottom = node.y + nodeEl.offsetHeight;
            
            // 检查节点是否与选择框相交
            if(node.x < right && nodeRight > left && node.y < bottom && nodeBottom > top){
              selectedIds.push(node.id);
            }
          }
          
          // 更新选中状态
          if(selectedIds.length > 0){
            setMultipleSelected(selectedIds);
          }
          
          selectionBox.remove();
        }
        state.selecting = null;
        return;
      }
      
      if(state.drag){
        const moved = state.drag.moved;
        const dragGroupId = state.drag.groupId;
        // 先记录本次拖动涉及的节点，供松开后重新判定分组归属
        const draggedIds = state.drag.nodeId != null && state.selectedNodeIds.includes(state.drag.nodeId)
          ? [...state.selectedNodeIds]
          : (state.drag.nodeId != null ? [state.drag.nodeId] : []);
        state.drag = null;
        // 拖拽期间跳过了画布尺寸重算与即时渲染，这里同步补偿最终状态
        flushConnectionsRender();
        renderMinimap();
        if(moved){
          // 分组整体拖动不改变成员归属；普通拖动先按落点重新判定进/出组再拍快照，
          // 使「移动+进出组」合并为同一个撤销点（safeAutoSave 内部会补拍快照，重复内容自动去重）
          if(!dragGroupId && typeof updateNodeGroupMembership === 'function'){
            draggedIds.forEach(nodeId => updateNodeGroupMembership(nodeId));
          }
          captureHistorySnapshot();
        }
      }
      if(state.panning){
        state.panning = null;
        canvasContainer.classList.remove('panning');
        renderMinimap();
      }
      if(state.connecting){
        const fromNode = state.nodes.find(n => n.id === state.connecting.fromId);
        const containerRect = canvasContainer.getBoundingClientRect();
        const mouseX = (e.clientX - containerRect.left - state.panX) / state.zoom;
        const mouseY = (e.clientY - containerRect.top - state.panY) / state.zoom;
        const PROXIMITY_DIST = 50;

        // 辅助：计算鼠标到端口中心的距离
        function distToPort(portEl){
          return getPortDistance(portEl, mouseX, mouseY);
        }

        if(fromNode && fromNode.type === 'panorama'){
          // 360全景节点输出 → 导演台环境端口等（注册表驱动）
          const envPort = findNearestConnectablePort(mouseX, mouseY, 'panorama', PROXIMITY_DIST);
          if(envPort){
            const connArray = state[envPort.portCfg.connectionType] || state.connections;
            const exists = connArray.some(c => c.from === fromNode.id && c.to === envPort.nodeId && c.portType === envPort.portType);
            if(!exists){
              connArray.push({ id: state.nextConnId++, from: fromNode.id, to: envPort.nodeId, portType: envPort.portType });
              if(typeof envPort.portCfg.onConnect === 'function'){
                envPort.portCfg.onConnect(fromNode, envPort.node);
              }
              renderAllConnections();
              safeAutoSave();
            }
          }
        }

        if(fromNode && fromNode.type === 'image'){
          // 通过注册表查找所有可接受图片节点的端口（image_to_video、digital_human 等）
          let imgConnected = false;
          {
            const i2vPort = findNearestConnectablePort(mouseX, mouseY, 'image', PROXIMITY_DIST);
            if(i2vPort && connectToRegisteredImagePort(fromNode, i2vPort)){
              imgConnected = true;
            }
          }

          // 图片节点参考端口
          if(!imgConnected){
            let nearestRefPort = null;
            let nearestRefDist = PROXIMITY_DIST;
            for(const node of state.nodes){
              if(node.type !== 'image' || node.id === fromNode.id) continue;
              const toEl = canvasEl.querySelector(`.node[data-node-id="${node.id}"]`);
              if(!toEl) continue;
              const portEl = toEl.querySelector('.port.reference');
              if(!portEl) continue;
              const { dist } = distToPort(portEl);
              if(dist < nearestRefDist){
                nearestRefDist = dist;
                nearestRefPort = node;
              }
            }
            if(nearestRefPort){
              const exists = state.referenceConnections.some(c => c.from === fromNode.id && c.to === nearestRefPort.id);
              if(!exists){
                state.referenceConnections.push({ id: state.nextReferenceConnId++, from: fromNode.id, to: nearestRefPort.id });
                if(nearestRefPort.updateReferenceImages) nearestRefPort.updateReferenceImages();
                renderReferenceConnections();
                imgConnected = true;
              }
            }
          }

          // 分镜节点首帧/尾帧端口：取更近的可连接端口
          if(!imgConnected){
            let nearestSF = null;
            let nearestSFDist = PROXIMITY_DIST;
            let nearestKind = null;
            for(const node of state.nodes){
              if(node.type !== 'shot_frame') continue;
              const toEl = canvasEl.querySelector(`.node[data-node-id="${node.id}"]`);
              if(!toEl) continue;
              const shotPorts = [
                { kind: 'first', el: toEl.querySelector('.first-frame-port') },
                { kind: 'last', el: toEl.querySelector('.last-frame-port') }
              ];
              for(const shotPort of shotPorts){
                if(!shotPort.el) continue;
                if(shotPort.kind === 'last' && (shotPort.el.classList.contains('disabled') || shotPort.el.offsetParent === null)) continue;
                const { dist } = distToPort(shotPort.el);
                if(dist < nearestSFDist){
                  nearestSFDist = dist;
                  nearestSF = node;
                  nearestKind = shotPort.kind;
                }
              }
            }
            if(nearestSF && fromNode.data.url){
              const nodeEl = canvasEl.querySelector(`.node[data-node-id="${nearestSF.id}"]`);
              if(nearestKind === 'last'){
                if(nodeEl && typeof nodeEl._applyLastFrameFromImage === 'function'){
                  nodeEl._applyLastFrameFromImage(fromNode);
                }
              } else {
                state.firstFrameConnections = state.firstFrameConnections.filter(c => c.to !== nearestSF.id);
                state.firstFrameConnections.push({ id: state.nextFirstFrameConnId++, from: fromNode.id, to: nearestSF.id });
                nearestSF.data.firstFrameDismissed = false;
                nearestSF.data.previewImageUrl = fromNode.data.url;
                if(typeof nearestSF.syncFrameAutoPrompt === 'function') nearestSF.syncFrameAutoPrompt();
                if(nodeEl){
                  const img = nodeEl.querySelector('.shot-frame-preview-image');
                  const field = nodeEl.querySelector('.shot-frame-preview-field');
                  if(img){ img.src = proxyImageUrl(fromNode.data.url); img.style.display = 'block'; }
                  if(field) field.style.display = 'block';
                }
                renderFirstFrameConnections();
                if(nodeEl && typeof nodeEl._updateVideoComputingPowerDisplay === 'function'){
                  nodeEl._updateVideoComputingPowerDisplay();
                }
              }
            }
          }
        }

        // 角色原音色口可连 TTS 音色输入，也可连生视频参考音频，按落点距离选择。
        // 对话组等其他节点的 voice 连线保持原逻辑不变。
        if(fromNode && state.connecting && state.connecting.fromPort === 'voice'){
          const voicePort = findNearestConnectablePort(mouseX, mouseY, 'voice', PROXIMITY_DIST);
          if(fromNode.type === 'character'){
            const videoAudioPort = findNearestConnectablePort(mouseX, mouseY, 'char_default_voice', PROXIMITY_DIST);
            if(videoAudioPort && (!voicePort || videoAudioPort.dist < voicePort.dist)){
              if(!fromNode.data || !fromNode.data.default_voice){
                showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_79b2784f8173") : "该角色暂无参考音频"), 'warning');
              } else {
                const exists = state.audioConnections.some(c =>
                  c.from === fromNode.id && c.to === videoAudioPort.nodeId
                  && c.portType === 'char_default_voice'
                );
                if(!exists){
                  state.audioConnections.push({
                    id: state.nextAudioConnId++,
                    from: fromNode.id,
                    to: videoAudioPort.nodeId,
                    portType: 'char_default_voice'
                  });
                  renderAudioConnections();
                  safeAutoSave();
                  showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_bb932a9e7ef9") : "已连接角色参考音频"), 'success');
                }
              }
            } else if(voicePort && typeof window.attachVoiceConnection === 'function'){
              window.attachVoiceConnection(fromNode, voicePort);
            }
          } else if(voicePort && fromNode.type === 'dialogue_group' && state.connecting.voiceLineIndex != null
              && typeof window.attachDialogueLineVoice === 'function'){
            window.attachDialogueLineVoice(fromNode, voicePort, state.connecting.voiceLineIndex);
          } else if(voicePort && typeof window.attachVoiceConnection === 'function'){
            window.attachVoiceConnection(fromNode, voicePort);
          }
        } else if(fromNode && state.connecting.fromPort === 'char_audio'){
          // 角色音频条目输出口：只连接受音频源节点的音频输入口（生视频/数字人等）。
          // 不写入目标 audioUrls——生成时按连线实时收集，角色替换/删除音频不出脏数据
          const charAudioPort = findNearestConnectablePort(mouseX, mouseY, 'char_audio', PROXIMITY_DIST);
          if(charAudioPort && fromNode.data && Array.isArray(fromNode.data.audios)
              && fromNode.data.audios.some(a => a && a.id === state.connecting.audioId)){
            const connArray = state[charAudioPort.portCfg.connectionType] || state.audioConnections;
            const exists = connArray.some(c =>
              c.from === fromNode.id && c.to === charAudioPort.nodeId
              && c.portType === 'char_audio' && c.audioId === state.connecting.audioId
            );
            if(!exists){
              const conn = {
                id: state.nextAudioConnId++,
                from: fromNode.id,
                to: charAudioPort.nodeId,
                portType: 'char_audio',
                audioId: state.connecting.audioId
              };
              connArray.push(conn);
              if(typeof charAudioPort.portCfg.onConnect === 'function'){
                charAudioPort.portCfg.onConnect(fromNode, charAudioPort.node, { conn: conn, audioId: conn.audioId });
              }
              renderAudioConnections();
              const targetEl = canvasEl.querySelector(`.node[data-node-id="${charAudioPort.nodeId}"]`);
              if(targetEl && typeof targetEl._updateAudioPreview === 'function') {
                targetEl._updateAudioPreview();
              }
              safeAutoSave()
            }
          }
        } else if(fromNode && (fromNode.type === 'character' || fromNode.type === 'location' || fromNode.type === 'props')){
          let assetConnected = false;
          const i2vPort = findNearestConnectablePort(mouseX, mouseY, fromNode.type, PROXIMITY_DIST);
          const i2vDist = i2vPort ? i2vPort.dist : Infinity;

          let nearestReferencePort = null;
          let nearestReferenceDist = PROXIMITY_DIST;

          for(const node of state.nodes){
            if(node.type !== 'image') continue;
            const toEl = canvasEl.querySelector(`.node[data-node-id="${node.id}"]`);
            if(!toEl) continue;
            const portEl = toEl.querySelector('.port.reference');
            if(!portEl) continue;
            const { dist } = distToPort(portEl);
            if(dist < nearestReferenceDist){
              nearestReferenceDist = dist;
              nearestReferencePort = { nodeId: node.id, node: node };
            }
          }

          if(i2vPort && i2vDist <= nearestReferenceDist){
            assetConnected = connectToRegisteredImagePort(fromNode, i2vPort);
          }

          if(!assetConnected && nearestReferencePort){
            const exists = state.referenceConnections.some(c => c.from === state.connecting.fromId && c.to === nearestReferencePort.nodeId);
            if(!exists){
              // 检查参考图数量限制
              const currentRefCount = state.referenceConnections.filter(c => c.to === nearestReferencePort.nodeId).length;
              const maxRefs = nearestReferencePort.node.data.model === 'gemini-3-pro-image-preview' ? 13 : 5;
              if(currentRefCount >= maxRefs){
                showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_e8c610c99c9b", { value0: maxRefs }) : `最多支持${maxRefs}张参考图`), 'error');
              } else {
                state.referenceConnections.push({
                  id: state.nextReferenceConnId++,
                  from: state.connecting.fromId,
                  to: nearestReferencePort.nodeId
                });
                // 更新目标节点的参考图显示
                if(nearestReferencePort.node.updateReferenceImages){
                  nearestReferencePort.node.updateReferenceImages();
                }
                renderReferenceConnections();
                safeAutoSave()
              }
            }
          }
        }

        // 如果从图生视频、去水印或高清修复节点拖拽，查找视频节点输入端口
        if(fromNode && (fromNode.type === 'image_to_video' || fromNode.type === 'video_watermark' || fromNode.type === 'video_enhance')){
          let nearestPort = null;
          let nearestDist = PROXIMITY_DIST;
          for(const node of state.nodes){
            if(node.type !== 'video') continue;
            const toEl = canvasEl.querySelector(`.node[data-node-id="${node.id}"]`);
            if(!toEl) continue;
            const portEl = toEl.querySelector('.port.input');
            if(!portEl) continue;
            const { dist } = distToPort(portEl);
            if(dist < nearestDist){
              nearestDist = dist;
              nearestPort = { nodeId: node.id };
            }
          }

          if(nearestPort){
            const exists = state.connections.some(c => c.from === state.connecting.fromId && c.to === nearestPort.nodeId);
            if(!exists){
              state.connections.push({
                id: state.nextConnId++,
                from: state.connecting.fromId,
                to: nearestPort.nodeId
              });
            }
          }
        }
        
        // 如果从视频节点拖拽，查找去水印、对话组和图生视频的视频输入端口
        if(fromNode && fromNode.type === 'video'){
          {
            const registryVideoPort = typeof findNearestConnectablePort === 'function'
              ? findNearestConnectablePort(mouseX, mouseY, 'video', PROXIMITY_DIST)
              : null;
            let nearestVideoInputPort = null;
            let nearestVideoRefPort = null;
            let nearestVideoDist = PROXIMITY_DIST;
            let nearestVideoRefDist = PROXIMITY_DIST;
            for(const node of state.nodes){
              const toEl = canvasEl.querySelector(`.node[data-node-id="${node.id}"]`);
              if(!toEl) continue;
              // 对话组节点的视频输入端口
              if(node.type === 'dialogue_group'){
                const portEl = toEl.querySelector('.port.video-input-port');
                if(portEl && !portEl.classList.contains('disabled')){
                  const { dist } = distToPort(portEl);
                  if(dist < nearestVideoDist){
                    nearestVideoDist = dist;
                    nearestVideoInputPort = { nodeId: node.id };
                  }
                }
              }
              // 图生视频节点的视频参考端口
              if(node.type === 'image_to_video'){
                const portEl = toEl.querySelector('.video-ref-input-port');
                if(portEl && !portEl.classList.contains('disabled')){
                  const { dist } = distToPort(portEl);
                  if(dist < nearestVideoRefDist){
                    nearestVideoRefDist = dist;
                    nearestVideoRefPort = { nodeId: node.id };
                  }
                }
              }
            }

            var registryDist = registryVideoPort ? registryVideoPort.dist : Infinity;
            var dialogueDist = nearestVideoInputPort ? nearestVideoDist : Infinity;
            var refDist = nearestVideoRefPort ? nearestVideoRefDist : Infinity;
            // 去水印等注册入口比对话组、视频参考口更近时，走普通 connections
            if(registryVideoPort && registryDist <= dialogueDist && registryDist <= refDist){
              const connType = (registryVideoPort.portCfg && registryVideoPort.portCfg.connectionType) || 'connections';
              const connArray = state[connType] || state.connections;
              const exists = connArray.some(c => c.from === fromNode.id && c.to === registryVideoPort.nodeId);
              const occupied = connArray.some(c => c.to === registryVideoPort.nodeId);
              if(!exists && !occupied){
                const connIdKey = connType === 'videoConnections' ? 'nextVideoConnId' : 'nextConnId';
                connArray.push({
                  id: state[connIdKey]++,
                  from: fromNode.id,
                  to: registryVideoPort.nodeId
                });
                if(registryVideoPort.portCfg && typeof registryVideoPort.portCfg.onConnect === 'function'){
                  registryVideoPort.portCfg.onConnect(fromNode, registryVideoPort.node);
                }
                safeAutoSave();
              }
            } else if(nearestVideoRefPort && (!nearestVideoInputPort || nearestVideoRefDist <= nearestVideoDist)){
              const exists = state.videoConnections.some(c =>
                c.from === fromNode.id && c.to === nearestVideoRefPort.nodeId && c.portType === 'video-ref'
              );
              if(!exists){
                state.videoConnections.push({
                  id: state.nextVideoConnId++,
                  from: fromNode.id,
                  to: nearestVideoRefPort.nodeId,
                  portType: 'video-ref'
                });
                const targetNode = state.nodes.find(n => n.id === nearestVideoRefPort.nodeId);
                if(targetNode && fromNode.data.url){
                  if(!targetNode.data.videoUrls) targetNode.data.videoUrls = [];
                  targetNode.data.videoUrls.push({name: fromNode.data.name || '连接的视频', url: fromNode.data.url});
                }
                renderVideoConnections();
                // 更新目标节点的视频预览显示
                if(targetNode){
                  const targetEl = canvasEl.querySelector(`.node[data-node-id="${targetNode.id}"]`);
                  if(targetEl && typeof targetEl._updateVideoPreview === 'function') {
                    targetEl._updateVideoPreview();
                  }
                }
                safeAutoSave()
              }
            } else if(nearestVideoInputPort){
              const exists = state.videoConnections.some(c => c.from === fromNode.id && c.to === nearestVideoInputPort.nodeId);
              if(!exists){
                const existingConn = state.videoConnections.find(c => c.to === nearestVideoInputPort.nodeId);
                if(existingConn){
                  showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_21655d2ee44d") : "该对话组节点已有视频连接，一个对话组只能连接一个情感参考视频"), 'warning');
                } else {
                  state.videoConnections.push({
                    id: state.nextVideoConnId++,
                    from: fromNode.id,
                    to: nearestVideoInputPort.nodeId
                  });
                  renderVideoConnections();
                  showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_c5216a65defb") : "视频已连接作为情感参考"), 'success');
                  safeAutoSave()
                }
              }
            } else {
              let nearRetiredPort = false;
              for(const node of state.nodes){
                if(node.type !== 'dialogue_group') continue;
                const toEl = canvasEl.querySelector(`.node[data-node-id="${node.id}"]`);
                if(!toEl) continue;
                const portEl = toEl.querySelector('.port.video-input-port');
                if(!portEl || !portEl.classList.contains('disabled')) continue;
                const { dist } = distToPort(portEl);
                if(dist < PROXIMITY_DIST){
                  nearRetiredPort = true;
                  break;
                }
              }
              if(nearRetiredPort){
                const retiredMsg = (typeof window.t === 'function' && window.t('dialogue_video_port_retired') !== 'dialogue_video_port_retired')
                  ? window.t('dialogue_video_port_retired')
                  : '对话组已不再接收情感参考视频，请在文字转语音节点中设置情感参考音频。';
                showToast(retiredMsg, 'warning');
              }
            }
          }
        }

        // 如果从音频节点拖拽，通过注册表查找所有音频输入端口
        if(fromNode && fromNode.type === 'audio'){
          const audioPort = findNearestConnectablePort(mouseX, mouseY, 'audio', PROXIMITY_DIST);
          if(audioPort && audioPort.portType === 'voice' && typeof window.attachVoiceConnection === 'function'){
            window.attachVoiceConnection(fromNode, audioPort);
          } else if(audioPort){
            const connArray = state[audioPort.portCfg.connectionType] || state.audioConnections;
            const exists = connArray.some(c =>
              c.from === fromNode.id && c.to === audioPort.nodeId
            );
            if(!exists){
              connArray.push({
                id: state.nextAudioConnId++,
                from: fromNode.id,
                to: audioPort.nodeId
              });
              const targetNode = audioPort.node;
              // 优先使用注册表的 onConnect 回调，否则使用默认行为
              if(typeof audioPort.portCfg.onConnect === 'function'){
                audioPort.portCfg.onConnect(fromNode, targetNode);
              } else {
                // 默认行为：追加到 audioUrls 数组
                if(targetNode && fromNode.data.url){
                  if(!targetNode.data.audioUrls) targetNode.data.audioUrls = [];
                  targetNode.data.audioUrls.push({name: fromNode.data.name || '连接的音频', url: fromNode.data.url});
                }
              }
              renderAudioConnections();
              // 更新目标节点的音频预览显示
              const targetEl = canvasEl.querySelector(`.node[data-node-id="${targetNode.id}"]`);
              if(targetEl && typeof targetEl._updateAudioPreview === 'function') {
                targetEl._updateAudioPreview();
              }
              safeAutoSave()
            }
          }
        }

        // 清除所有端口高亮
        for(const portEl of canvasEl.querySelectorAll('.can-connect')){
          portEl.classList.remove('can-connect');
        }
        
        state.connecting = null;
        // 清理拖拽连线的虚线预览（常驻 path，需显式隐藏）
        updateTempConnLine(null);
        renderAllConnections();
      }
    });

    // 缩放合并入口：单按钮弹出菜单（放大/缩小/适合屏幕/固定缩放档）
    const zoomMenuBtn = document.getElementById('zoomMenuBtn');
    const zoomMenu = document.getElementById('zoomMenu');

    function setZoomMenuOpen(open){
      if(!zoomMenu) return;
      zoomMenu.classList.toggle('open', open);
      zoomMenu.setAttribute('aria-hidden', open ? 'false' : 'true');
      if(zoomMenuBtn) zoomMenuBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
    }

    if(zoomMenuBtn){
      zoomMenuBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        setZoomMenuOpen(!zoomMenu.classList.contains('open'));
      });
    }

    if(zoomMenu){
      zoomMenu.addEventListener('click', (e) => {
        const item = e.target.closest('.zoom-menu-item');
        if(!item) return;
        e.stopPropagation();
        const action = item.dataset.zoomAction;
        if(action === 'in') zoomIn();
        else if(action === 'out') zoomOut();
        else if(action === 'fit') zoomToFit();
        else if(action === '50') setZoom(0.5);
        else if(action === '100') setZoom(1);
        else if(action === '200') setZoom(2);
        setZoomMenuOpen(false);
      });

      // 点击菜单外或按 Esc 关闭
      document.addEventListener('click', (e) => {
        if(!zoomMenu.classList.contains('open')) return;
        if(e.target.closest('#zoomMenu') || e.target.closest('#zoomMenuBtn')) return;
        setZoomMenuOpen(false);
      });
      document.addEventListener('keydown', (e) => {
        if(e.key === 'Escape') setZoomMenuOpen(false);
      });
    }

    // 缩略图点击导航
    minimap.addEventListener('mousedown', (e) => {
      e.stopPropagation();
      if(!state.minimapState || state.nodes.length === 0) return;
      
      const rect = minimapContent.getBoundingClientRect();
      const clickX = e.clientX - rect.left;
      const clickY = e.clientY - rect.top;
      
      const { minX, minY, scale } = state.minimapState;
      const containerRect = canvasContainer.getBoundingClientRect();
      
      // 计算点击位置对应的画布坐标
      const canvasX = (clickX - MINIMAP_PADDING) / scale + minX;
      const canvasY = (clickY - MINIMAP_PADDING) / scale + minY;
      
      // 将该位置移动到视口中心
      state.panX = Math.min(0, -(canvasX - containerRect.width / state.zoom / 2) * state.zoom);
      state.panY = Math.min(0, -(canvasY - containerRect.height / state.zoom / 2) * state.zoom);
      
      applyTransform();
      renderAllConnections();
      renderMinimap();
    });

    // 保存按钮点击事件
    document.getElementById('saveBtn').addEventListener('click', (e) => {
      e.stopPropagation();
      // 409 冲突态（工作流已被其他会话覆盖）：按钮语义切换为打开冲突解决
      // 对话框，由用户选择「用本地版本覆盖」或「使用服务器版本」
      if(e.currentTarget.classList.contains('save-conflict')){
        showSaveConflictDialog();
        return;
      }
      saveWorkflow();
    });

    // 保存冲突对话框不提供关闭入口（无 × 按钮、无遮罩/ESC 关闭），
    // 必须二选一解决冲突，防止用户误关导致本地未保存修改丢失
    document.getElementById('saveConflictUseServerBtn').addEventListener('click', () => {
      resolveSaveConflict(false);
    });
    document.getElementById('saveConflictUseLocalBtn').addEventListener('click', () => {
      resolveSaveConflict(true);
    });

    // 时间轴控制按钮事件
    document.getElementById('timelineToggleBtn').addEventListener('click', (e) => {
      e.stopPropagation();
      state.timeline.visible = false;
      renderTimeline();
      document.getElementById('timelineExpandBtn').style.display = 'flex';
    });

    document.getElementById('timelineExpandBtn').addEventListener('click', (e) => {
      e.stopPropagation();
      state.timeline.visible = true;
      renderTimeline();
    });

    document.getElementById('timelineClearBtn').addEventListener('click', (e) => {
      e.stopPropagation();
      if(confirm((typeof window !== 'undefined' && window.t ? window.t("legacy_b94414f0d2ec") : "确定要清空时间轴吗？"))){
        state.timeline.clips = [];
        state.timeline.audioClips = [];
        state.timeline.selectedClipId = null;
        state.timeline.selectedAudioClipId = null;
        // 清空柱子中的片段引用
        state.timeline.pillars.forEach(pillar => {
          pillar.videoClipIds = [];
          pillar.audioClipIds = [];
        });
        renderTimeline();
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_e1b920601673") : "时间轴已清空"), 'success');
        safeAutoSave()
      }
    });

    document.getElementById('timelineExportDraftBtn').addEventListener('click', (e) => {
      e.stopPropagation();
      exportTimelineToDraft();
    });

    document.getElementById('timelineExportVideoBtn').addEventListener('click', (e) => {
      e.stopPropagation();
      exportTimelineToVideo();
    });

    document.getElementById('timelineExportAssetsBtn').addEventListener('click', (e) => {
      e.stopPropagation();
      exportTimelineAssets();
    });

    // v2 多轨时间轴工具栏（timeline_tracks.js）；垃圾桶入口已移到左下角「失物找回」（timeline_trash.js）
    document.getElementById('timelineDelRefBtn').addEventListener('click', (e) => {
      e.stopPropagation();
      if (typeof ttDeleteSelectedClips === 'function') ttDeleteSelectedClips();
    });
    document.getElementById('trashEntryBtn').addEventListener('click', (e) => {
      e.stopPropagation();
      openTrashModal();
    });
    document.getElementById('timelineUndoBtn').addEventListener('click', (e) => {
      e.stopPropagation();
      if (typeof ttUndoTimelineChange === 'function') {
        ttUndoTimelineChange();
      } else if (typeof undoWorkflowChange === 'function') {
        undoWorkflowChange();
      }
    });
    document.getElementById('timelineSplitBtn').addEventListener('click', (e) => {
      e.stopPropagation();
      if (window.TimelineTracks) window.TimelineTracks.split();
    });
    document.getElementById('timelineZoomInBtn').addEventListener('click', (e) => {
      e.stopPropagation();
      if (window.TimelineTracks) window.TimelineTracks.zoomIn();
    });
    document.getElementById('timelineZoomOutBtn').addEventListener('click', (e) => {
      e.stopPropagation();
      if (window.TimelineTracks) window.TimelineTracks.zoomOut();
    });
    document.getElementById('ttPlayBtn').addEventListener('click', (e) => {
      e.stopPropagation();
      if (window.TimelineTracks && typeof ttTogglePlay === 'function') ttTogglePlay();
    });
    document.getElementById('ttStopBtn').addEventListener('click', (e) => {
      e.stopPropagation();
      if (typeof ttStopPlayback === 'function') ttStopPlayback();
    });

    // ========== 角色和场景选择功能 ==========
    
    // 打开角色选择模态框
    async function openCharacterModal() {
      const modal = document.getElementById('characterModal');
      const worldSelect = document.getElementById('characterWorldSelect');
      
      // 加载世界列表
      await loadWorldsToSelect(worldSelect);
      
      // 如果有默认世界，自动选择并加载角色
      if (state.defaultWorldId) {
        worldSelect.value = state.defaultWorldId;
        await loadCharacters(state.defaultWorldId);
      }
      
      modal.classList.add('show');
      modal.setAttribute('aria-hidden', 'false');
    }
    
    // 打开场景选择模态框
    async function openLocationModal() {
      const modal = document.getElementById('locationModal');
      const worldSelect = document.getElementById('locationWorldSelect');
      
      // 加载世界列表
      await loadWorldsToSelect(worldSelect);
      
      // 如果有默认世界，自动选择并加载场景
      if (state.defaultWorldId) {
        worldSelect.value = state.defaultWorldId;
        await loadLocations(state.defaultWorldId);
      }
      
      modal.classList.add('show');
      modal.setAttribute('aria-hidden', 'false');
    }
    
    // 打开道具选择模态框
    async function openPropsModal() {
      const modal = document.getElementById('propsModal');
      const worldSelect = document.getElementById('propsWorldSelect');
      
      // 加载世界列表
      await loadWorldsToSelect(worldSelect);
      
      // 如果有默认世界，自动选择并加载道具
      if (state.defaultWorldId) {
        worldSelect.value = state.defaultWorldId;
        await loadProps(state.defaultWorldId);
      }
      
      modal.classList.add('show');
      modal.setAttribute('aria-hidden', 'false');
    }
    
    // 为分镜选择道具打开模态框（供 nodes.js 调用）
    window.openPropsModalForShot = async function() {
      const modal = document.getElementById('propsModal');
      const worldSelect = document.getElementById('propsWorldSelect');
      
      // 加载世界列表
      await loadWorldsToSelect(worldSelect);
      
      // 如果有默认世界，自动选择并加载道具
      if (state.defaultWorldId) {
        worldSelect.value = state.defaultWorldId;
        await loadProps(state.defaultWorldId);
      }
      
      modal.classList.add('show');
      modal.setAttribute('aria-hidden', 'false');
    };
    
    // 加载世界列表到选择器
    async function loadWorldsToSelect(selectElement) {
      const authToken = getAuthToken();
      const userId = getUserId();

      // 兼容期双写：登录态以 localStorage.auth_token 为准
      if (!authToken || !userId) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_41c08201f2e6") : "请先登录后再操作"), 'error');
        return;
      }
      
      try {
        const response = await fetch('/api/worlds?page=1&page_size=100', {
          headers: {
            'Authorization': authToken,
            'X-User-Id': userId
          }
        });
        
        const result = await response.json();
        
        if (result.code === 0 && result.data && result.data.data) {
          selectElement.innerHTML = '<option value="">请选择世界...</option>';
          result.data.data.forEach(world => {
            const option = document.createElement('option');
            option.value = world.id;
            option.textContent = world.name;
            selectElement.appendChild(option);
          });
        } else if (result.code === -1 && result.message === 'user_id is required') {
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_aa2943a75de2") : "登录状态已失效，请重新登录"), 'error');
        }
      } catch (error) {
        console.error('加载世界列表失败:', error);
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_0bd4ca22c268") : "加载世界列表失败"), 'error');
      }
    }
    
    // 加载角色列表
    async function loadCharacters(worldId, keyword = '') {
      const authToken = getAuthToken();
      const userId = getUserId();

      // 兼容期双写：登录态以 localStorage.auth_token 为准
      if (!authToken || !userId) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_41c08201f2e6") : "请先登录后再操作"), 'error');
        document.getElementById('characterModal')?.classList.remove('show');
        return;
      }
      
      const listEl = document.getElementById('characterList');
      
      if (!worldId) {
        listEl.innerHTML = '<div style="text-align: center; color: #9ca3af; padding: 40px 20px;">请先选择世界</div>';
        return;
      }
      
      listEl.innerHTML = '<div style="text-align: center; color: #9ca3af; padding: 40px 20px;">加载中...</div>';
      
      try {
        const url = new URL('/api/characters', window.location.origin);
        url.searchParams.append('world_id', worldId);
        if (keyword) url.searchParams.append('keyword', keyword);
        
        const response = await fetch(url, {
          headers: {
            'Authorization': authToken,
            'X-User-Id': userId
          }
        });
        
        const result = await response.json();
        
        if (result.code === 0 && result.data && result.data.data) {
          if (result.data.data.length === 0) {
            listEl.innerHTML = '<div style="text-align: center; color: #9ca3af; padding: 40px 20px;">暂无角色</div>';
            return;
          }
          
          listEl.innerHTML = result.data.data.map(character => `
            <div class="character-item" data-character-id="${escapeHtml(String(character.id))}" style="padding: 12px; margin-bottom: 10px;">
              <div style="display: flex; gap: 12px; align-items: start;">
                ${character.reference_image ? `<img src="${escapeHtml(character.reference_image)}" style="width: 60px; height: 60px; object-fit: cover; border-radius: 6px; border: 1px solid var(--border);" />` : '<div class="asset-item-placeholder" style="width: 60px; height: 60px; border-radius: 6px; display: flex; align-items: center; justify-content: center; font-size: 12px;">无图片</div>'}
                <div style="flex: 1;">
                  <div class="asset-item-title" style="font-size: 14px; margin-bottom: 4px;">${escapeHtml(character.name)}</div>
                  ${character.age ? `<div class="asset-item-desc" style="font-size: 12px; margin-bottom: 2px;">年龄: ${escapeHtml(character.age)}</div>` : ''}
                  ${character.identity ? `<div class="asset-item-desc" style="font-size: 12px;">${escapeHtml(character.identity)}</div>` : ''}
                </div>
              </div>
            </div>
          `).join('');
          
          // 添加点击事件（hover 由 CSS .character-item:hover 处理，兼容暗色）
          listEl.querySelectorAll('.character-item').forEach(item => {
            item.addEventListener('click', () => {
              const characterId = item.dataset.characterId;
              const character = result.data.data.find(c => c.id == characterId);
              if (character) {
                const nodeId = createCharacterNode(character);
                document.getElementById('characterModal').classList.remove('show');
                renderMinimap();
                startNodePlacing(nodeId);
              }
            });
          });
        }
      } catch (error) {
        console.error('加载角色列表失败:', error);
        listEl.innerHTML = '<div style="text-align: center; color: #ef4444; padding: 40px 20px;">加载失败</div>';
      }
    }
    
    // 后返回的搜索结果不能盖掉更新的一次请求
    let locationListRequestSeq = 0;

    // 加载场景列表
    async function loadLocations(worldId, keyword = '') {
      const requestSeq = ++locationListRequestSeq;
      const authToken = getAuthToken();
      const userId = getUserId();

      // 兼容期双写：登录态以 localStorage.auth_token 为准
      if (!authToken || !userId) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_41c08201f2e6") : "请先登录后再操作"), 'error');
        document.getElementById('locationModal')?.classList.remove('show');
        return;
      }
      
      const listEl = document.getElementById('locationList');
      if (!listEl || requestSeq !== locationListRequestSeq) return;
      
      if (!worldId) {
        listEl.innerHTML = '<div style="text-align: center; color: #9ca3af; padding: 40px 20px;">请先选择世界</div>';
        return;
      }
      
      listEl.innerHTML = '<div style="text-align: center; color: #9ca3af; padding: 40px 20px;">加载中...</div>';
      
      try {
        const url = new URL('/api/locations', window.location.origin);
        url.searchParams.append('world_id', worldId);
        const trimmedKeyword = String(keyword || '').trim();
        if (trimmedKeyword) url.searchParams.append('keyword', trimmedKeyword);
        
        const response = await fetch(url, {
          headers: {
            'Authorization': authToken,
            'X-User-Id': userId
          }
        });
        
        const result = await response.json();
        if (requestSeq !== locationListRequestSeq) return;
        
        if (result.code === 0 && result.data && result.data.data) {
          if (result.data.data.length === 0) {
            listEl.innerHTML = '<div style="text-align: center; color: #9ca3af; padding: 40px 20px;">暂无场景</div>';
            return;
          }
          
          listEl.innerHTML = result.data.data.map(location => `
            <div class="location-item" data-location-id="${escapeHtml(String(location.id))}" style="padding: 12px; margin-bottom: 10px;">
              <div style="display: flex; gap: 12px; align-items: start;">
                ${location.reference_image ? `<img src="${escapeHtml(location.reference_image)}" style="width: 80px; height: 60px; object-fit: cover; border-radius: 6px; border: 1px solid var(--border);" />` : '<div class="asset-item-placeholder" style="width: 80px; height: 60px; border-radius: 6px; display: flex; align-items: center; justify-content: center; font-size: 12px;">无图片</div>'}
                <div style="flex: 1;">
                  <div class="asset-item-title" style="font-size: 14px; margin-bottom: 4px;">${escapeHtml(location.name)}</div>
                  ${location.description ? `<div class="asset-item-desc" style="font-size: 12px; line-height: 1.4;">${escapeHtml(location.description.slice(0, 100))}${location.description.length > 100 ? '...' : ''}</div>` : ''}
                </div>
              </div>
            </div>
          `).join('');
          
          // 添加点击事件（hover 由 CSS .location-item:hover 处理，兼容暗色）
          listEl.querySelectorAll('.location-item').forEach(item => {
            item.addEventListener('click', () => {
              const locationId = item.dataset.locationId;
              const location = result.data.data.find(l => l.id == locationId);
              if (location) {
                // 检查是否有分镜选择上下文（从 nodes.js 传递过来）
                if (window.currentLocationSelectionContext) {
                  // 调用 nodes.js 中的 selectLocation 函数来更新分镜数据
                  if (typeof window.selectLocation === 'function') {
                    window.selectLocation(location);
                  }
                } else {
                  // 没有上下文，创建场景节点
                  const nodeId = createLocationNode(location);
                  document.getElementById('locationModal').classList.remove('show');
                  renderMinimap();
                  startNodePlacing(nodeId);
                }
              }
            });
          });
        }
      } catch (error) {
        if (requestSeq !== locationListRequestSeq) return;
        console.error('加载场景列表失败:', error);
        listEl.innerHTML = '<div style="text-align: center; color: #ef4444; padding: 40px 20px;">加载失败</div>';
      }
    }
    
    // 加载道具列表
    async function loadProps(worldId, keyword = '') {
      const authToken = getAuthToken();
      const userId = getUserId();

      // 兼容期双写：登录态以 localStorage.auth_token 为准
      if (!authToken || !userId) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_41c08201f2e6") : "请先登录后再操作"), 'error');
        document.getElementById('propsModal')?.classList.remove('show');
        return;
      }
      
      const listEl = document.getElementById('propsList');
      
      if (!worldId) {
        listEl.innerHTML = '<div style="text-align: center; color: #9ca3af; padding: 40px 20px;">请先选择世界</div>';
        return;
      }
      
      listEl.innerHTML = '<div style="text-align: center; color: #9ca3af; padding: 40px 20px;">加载中...</div>';
      
      try {
        const url = new URL('/api/props', window.location.origin);
        url.searchParams.append('world_id', worldId);
        if (keyword) url.searchParams.append('keyword', keyword);
        
        const response = await fetch(url, {
          headers: {
            'Authorization': authToken,
            'X-User-Id': userId
          }
        });
        
        const result = await response.json();
        
        if (result.code === 0 && result.data && result.data.data) {
          if (result.data.data.length === 0) {
            listEl.innerHTML = '<div style="text-align: center; color: #9ca3af; padding: 40px 20px;">暂无道具</div>';
            return;
          }
          
          listEl.innerHTML = result.data.data.map(props => `
            <div class="props-item" data-props-id="${escapeHtml(String(props.id))}" style="padding: 12px; margin-bottom: 10px;">
              <div style="display: flex; gap: 12px; align-items: start;">
                ${props.reference_image ? `<img src="${escapeHtml(props.reference_image)}" style="width: 60px; height: 60px; object-fit: cover; border-radius: 6px; border: 1px solid var(--border);" />` : '<div class="asset-item-placeholder" style="width: 60px; height: 60px; border-radius: 6px; display: flex; align-items: center; justify-content: center; font-size: 12px;">无图片</div>'}
                <div style="flex: 1;">
                  <div class="asset-item-title" style="font-size: 14px; margin-bottom: 4px;">${escapeHtml(props.name)}</div>
                  ${props.content ? `<div class="asset-item-desc" style="font-size: 12px; line-height: 1.4;">${escapeHtml(props.content.slice(0, 100))}${props.content.length > 100 ? '...' : ''}</div>` : ''}
                </div>
              </div>
            </div>
          `).join('');
          
          // 添加点击事件（hover 由 CSS .props-item:hover 处理，兼容暗色）
          listEl.querySelectorAll('.props-item').forEach(item => {
            item.addEventListener('click', () => {
              const propsId = item.dataset.propsId;
              const props = result.data.data.find(p => p.id == propsId);
              if (props) {
                // 检查是否有分镜选择上下文（从 nodes.js 传递过来）
                if (window.currentPropsSelectionContext) {
                  // 调用 nodes.js 中的 addPropsToShot 函数来更新分镜数据
                  if (typeof window.addPropsToShot === 'function') {
                    window.addPropsToShot(props);
                  }
                } else {
                  // 没有上下文，创建道具节点
                  const nodeId = createPropsNode(props);
                  document.getElementById('propsModal').classList.remove('show');
                  renderMinimap();
                  startNodePlacing(nodeId);
                }
              }
            });
          });
        }
      } catch (error) {
        console.error('加载道具列表失败:', error);
        listEl.innerHTML = '<div style="text-align: center; color: #ef4444; padding: 40px 20px;">加载失败</div>';
      }
    }
    
    // ===== 角色节点音频输出 =====
    // 角色可新增多个音频条目，每个条目带独立输出口，可连线到生视频/数字人节点的音频输入。
    // 音频存 node.data.audios = [{ id, name, url }]（画布本地数据，随工作流序列化持久化）；
    // 连线存 audioConnections（portType:'char_audio' + audioId 稳定标识条目，删除条目连带删线）
    function genCharacterAudioId(){
      return 'ca_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 7);
    }

    function characterAudioListHtml(){
      return `
        <div class="field field-always-visible character-audio-field">
          <div class="label" data-i18n="character_audio_section">${window.t ? window.t('character_audio_section') : '角色音频'}</div>
          <div class="character-audio-list"></div>
          <div style="margin-top: 4px;">
            <button class="mini-btn character-audio-add-btn" type="button" data-i18n="character_audio_add">${window.t ? window.t('character_audio_add') : '+ 新增音频'}</button>
            <input class="character-audio-file-input" type="file" accept="audio/*" multiple style="display:none;" />
          </div>
        </div>
      `;
    }

    // 渲染角色音频条目列表（条目输出口 class 带 data-audio-id，供连线渲染按 audioId 定位）
    function renderCharacterAudioList(el, node){
      const listEl = el.querySelector('.character-audio-list');
      if(!listEl) return;
      const audios = (node.data && Array.isArray(node.data.audios)) ? node.data.audios : [];
      listEl.innerHTML = audios.map(audio => `
        <div class="character-audio-item" data-audio-id="${escapeHtml(audio.id)}">
          <div class="character-audio-info">
            <div class="character-audio-name" title="${escapeHtml(audio.name || '音频')}">🎵 ${escapeHtml(audio.name || '音频')}</div>
            ${audio.url ? `<audio controls src="${escapeHtml(audio.url)}" preload="none" style="width: 100%; height: 28px; border-radius: 4px; margin-top: 2px;"></audio>` : ''}
          </div>
          <button class="mini-btn char-audio-delete" type="button" title="${window.t ? window.t('node_delete_btn') : '删除'}">×</button>
          <div class="port output char-audio-output-port" data-audio-id="${escapeHtml(audio.id)}" data-port="char_audio" data-i18n="character_audio_output_port:title" title="${window.t ? window.t('character_audio_output_port') : '音频输出（连接到生视频节点）'}"></div>
        </div>
      `).join('');

      listEl.querySelectorAll('.character-audio-item').forEach(itemEl => {
        const audioId = itemEl.dataset.audioId;
        const deleteBtn = itemEl.querySelector('.char-audio-delete');
        if(deleteBtn){
          deleteBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            if(!node.data || !Array.isArray(node.data.audios)) return;
            node.data.audios = node.data.audios.filter(a => a.id !== audioId);
            // 删除条目连带删除该音频的连线
            state.audioConnections = state.audioConnections.filter(c =>
              !(c.from === node.id && c.portType === 'char_audio' && c.audioId === audioId));
            renderCharacterAudioList(el, node);
            renderAllConnections();
            safeAutoSave();
          });
        }
        const outputPort = itemEl.querySelector('.char-audio-output-port');
        if(outputPort){
          outputPort.addEventListener('mousedown', (e) => {
            e.preventDefault();
            e.stopPropagation();
            state.connecting = { fromId: node.id, startX: e.clientX, startY: e.clientY, fromPort: 'char_audio', audioId: audioId };
            canvasEl.style.cursor = 'crosshair';
          });
        }
      });
    }

    // 绑定「新增音频」按钮与文件选择上传
    function bindCharacterAudioEvents(el, node){
      const addBtn = el.querySelector('.character-audio-add-btn');
      const fileInput = el.querySelector('.character-audio-file-input');
      if(!addBtn || !fileInput) return;
      addBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        fileInput.click();
      });
      fileInput.addEventListener('change', async () => {
        const files = Array.from(fileInput.files || []);
        fileInput.value = '';
        if(!files.length) return;
        if(!node.data.audios || !Array.isArray(node.data.audios)) node.data.audios = [];
        for(const file of files){
          try{
            showToast(typeof window !== 'undefined' && window.t ? window.t('uploading_audio') : (typeof window !== 'undefined' && window.t ? window.t("legacy_ee3e87c97271") : "正在上传音频..."), 'info');
            const permanentUrl = await uploadFile(file);
            if(permanentUrl){
              node.data.audios.push({ id: genCharacterAudioId(), name: file.name, url: permanentUrl });
              showToast(typeof window !== 'undefined' && window.t ? window.t('audio_upload_success') : (typeof window !== 'undefined' && window.t ? window.t("legacy_ce5ccc149e3f") : "音频上传成功"), 'success');
            }
          }catch(error){
            console.error('音频上传失败:', error);
            showToast(typeof window !== 'undefined' && window.t ? window.t('audio_upload_failed') : (typeof window !== 'undefined' && window.t ? window.t("legacy_98a0015f299f") : "音频上传失败"), 'error');
          }
        }
        renderCharacterAudioList(el, node);
        renderAllConnections();
        safeAutoSave();
      });
    }

    // 带数据创建角色节点（用于恢复工作流）
    function createCharacterNodeWithData(nodeData) {
      const savedNextNodeId = state.nextNodeId;
      state.nextNodeId = nodeData.id;

      const id = state.nextNodeId++;
      const node = {
        id,
        type: 'character',
        title: nodeData.title || nodeData.data.name,
        x: nodeData.x,
        y: nodeData.y,
        data: nodeData.data
      };
      state.nodes.push(node);

      const el = document.createElement('div');
      el.className = 'node';
      el.dataset.nodeId = String(id);
      el.style.left = node.x + 'px';
      el.style.top = node.y + 'px';

      const character = nodeData.data;
      // 确保 reference_images 是数组
      if (character.reference_images && typeof character.reference_images === 'string') {
        try {
          character.reference_images = JSON.parse(character.reference_images);
        } catch (e) {
          character.reference_images = [];
        }
      }
      el.innerHTML = `
        <div class="node-header">
          <div class="node-title"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="vertical-align: middle; margin-right: 4px;"><circle cx="12" cy="8" r="3"/><path d="M6 21C6 17.6863 8.68629 15 12 15C15.3137 15 18 17.6863 18 21" stroke-linecap="round"/></svg>角色: ${escapeHtml(character.name)}</div>
          <button class="icon-btn" data-action="delete" title="删除">×</button>
        </div>
        <div class="node-body">
          ${character.reference_image ? `
            <div class="field">
              <div class="label">参考图</div>
              <img src="${escapeHtml(character.reference_image)}" class="preview character-preview-img" style="width: 100%; height: auto; border-radius: 8px; cursor: zoom-in;" />
              <div style="display: flex; gap: 8px; margin-top: 8px;">
                <button class="mini-btn character-download-btn" type="button" data-img-url="${escapeHtml(character.reference_image)}">下载图片</button>
              </div>
            </div>
          ` : ''}
          ${character.reference_images && Array.isArray(character.reference_images) && character.reference_images.length > 0 ? `
            <div class="field">
              <div class="label">多服装参考图</div>
              <div style="display: flex; flex-wrap: wrap; gap: 4px;">
                ${character.reference_images.map((img, idx) => `
                  <img src="${escapeHtml(img.url)}" class="preview character-multi-preview-img" data-ref-img="${escapeHtml(img.url)}" data-ref-label="${escapeHtml(img.label || '服装')}" style="width: 48px; height: 48px; object-fit: cover; border-radius: 4px; cursor: zoom-in;" />
                `).join('')}
              </div>
            </div>
          ` : ''}
          ${character.age ? `<div class="field"><div class="label">年龄</div><div>${escapeHtml(character.age)}</div></div>` : ''}
          ${character.identity ? `<div class="field"><div class="label">身份/职业</div><div>${escapeHtml(character.identity)}</div></div>` : ''}
          ${character.personality ? `<div class="field"><div class="label">性格</div><div style="font-size: 12px; line-height: 1.4;">${escapeHtml(character.personality.slice(0, 100))}${character.personality.length > 100 ? '...' : ''}</div></div>` : ''}
          ${character.behavior ? `<div class="field"><div class="label">行为习惯</div><div style="font-size: 12px; line-height: 1.4;">${escapeHtml(character.behavior.slice(0, 100))}${character.behavior.length > 100 ? '...' : ''}</div></div>` : ''}
          ${character.other_info ? `<div class="field"><div class="label">其他信息</div><div style="font-size: 12px; line-height: 1.4;">${escapeHtml(character.other_info.slice(0, 100))}${character.other_info.length > 100 ? '...' : ''}</div></div>` : ''}
          ${characterAudioListHtml()}
          <div class="field btn-row">
            <button class="mini-btn character-edit-btn" type="button">编辑</button>
          </div>
        </div>
        <div class="port output" data-port="output" title="输出"></div>
        <div class="port output voice-output-port" data-port="voice" data-i18n="character_voice_output_port:title" title="${window.t ? window.t('character_voice_output_port') : '音色输出'}"></div>
      `;

      // 添加调试按钮
      addDebugButtonToNode(el, node);

      renderCharacterAudioList(el, node);
      bindCharacterAudioEvents(el, node);

      canvasEl.appendChild(el);

      // 绑定事件
      const headerEl = el.querySelector('.node-header');
      const deleteBtn = el.querySelector('[data-action="delete"]');
      const editBtn = el.querySelector('.character-edit-btn');
      const outputPort = el.querySelector('.port.output');
      const voiceOutputPort = el.querySelector('.port.voice-output-port');

      deleteBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        removeNode(id);
      });

      // 图片点击放大事件
      const characterImg = el.querySelector('.character-preview-img');
      if (characterImg) {
        characterImg.addEventListener('click', (e) => {
          e.stopPropagation();
          openImageModal(character.reference_image, `角色: ${character.name}`);
        });
      }

      // 多服装参考图点击放大事件
      const multiImgList = el.querySelectorAll('.character-multi-preview-img');
      multiImgList.forEach((img) => {
        img.addEventListener('click', (e) => {
          e.stopPropagation();
          const imgUrl = img.dataset.refImg;
          const imgLabel = img.dataset.refLabel || '服装';
          openImageModal(imgUrl, `角色: ${character.name} - ${imgLabel}`);
        });
      });

      // 下载图片按钮事件
      const downloadImgBtn = el.querySelector('.character-download-btn');
      if (downloadImgBtn) {
        downloadImgBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          const imgUrl = downloadImgBtn.dataset.imgUrl;
          if (imgUrl) {
            downloadImage(imgUrl, `${character.name || '角色'}.png`);
          }
        });
      }

      editBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        openCharacterEditModal(id, character);
      });

      el.addEventListener('mousedown', (e) => {
        if(e.target.classList.contains('port')) return;
        e.stopPropagation();
        setSelected(id);
      });

      headerEl.addEventListener('mousedown', (e) => {
        if(e.target.classList.contains('port')) return;
        e.preventDefault();
        e.stopPropagation();
        // 如果节点不在选中列表中，才调用setSelected（这会清空其他选中）
        if(!state.selectedNodeIds.includes(id)){
          setSelected(id);
        }
        initNodeDrag(id, e.clientX, e.clientY);
      });

      if(outputPort) {
        outputPort.addEventListener('mousedown', (e) => {
          e.preventDefault();
          e.stopPropagation();
          state.connecting = { fromId: id, startX: e.clientX, startY: e.clientY };
          canvasEl.style.cursor = 'crosshair';
        });
      }
      if(voiceOutputPort) {
        voiceOutputPort.addEventListener('mousedown', (e) => {
          e.preventDefault();
          e.stopPropagation();
          state.connecting = { fromId: id, startX: e.clientX, startY: e.clientY, fromPort: 'voice' };
          canvasEl.style.cursor = 'crosshair';
        });
      }

      state.nextNodeId = Math.max(savedNextNodeId, nodeData.id + 1);
    }

    // 创建角色节点
    function createCharacterNode(character) {
      const id = state.nextNodeId++;
      const viewportPos = getViewportNodePosition();
      const x = viewportPos.x;
      const y = viewportPos.y;

      // 确保 reference_images 是数组
      if (character.reference_images && typeof character.reference_images === 'string') {
        try {
          character.reference_images = JSON.parse(character.reference_images);
        } catch (e) {
          character.reference_images = [];
        }
      }

      const node = {
        id,
        type: 'character',
        title: character.name,
        x,
        y,
        data: character
      };
      state.nodes.push(node);

      const el = document.createElement('div');
      el.className = 'node';
      el.dataset.nodeId = String(id);
      el.style.left = node.x + 'px';
      el.style.top = node.y + 'px';
      
      el.innerHTML = `
        <div class="node-header">
          <div class="node-title"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="vertical-align: middle; margin-right: 4px;"><circle cx="12" cy="8" r="3"/><path d="M6 21C6 17.6863 8.68629 15 12 15C15.3137 15 18 17.6863 18 21" stroke-linecap="round"/></svg>角色: ${escapeHtml(character.name)}</div>
          <button class="icon-btn" data-action="delete" title="删除">×</button>
        </div>
        <div class="node-body">
          ${character.reference_image ? `
            <div class="field field-always-visible">
              <div class="label">参考图</div>
              <img src="${escapeHtml(character.reference_image)}" class="preview character-preview-img" style="width: 100%; height: auto; border-radius: 8px; cursor: zoom-in;" />
            </div>
          ` : ''}
          ${character.reference_images && Array.isArray(character.reference_images) && character.reference_images.length > 0 ? `
            <div class="field field-always-visible">
              <div class="label">多服装参考图</div>
              <div style="display: flex; flex-wrap: wrap; gap: 4px;">
                ${character.reference_images.map((img, idx) => `
                  <img src="${escapeHtml(img.url)}" class="preview character-multi-preview-img" data-ref-img="${escapeHtml(img.url)}" data-ref-label="${escapeHtml(img.label || '服装')}" style="width: 48px; height: 48px; object-fit: cover; border-radius: 4px; cursor: zoom-in;" />
                `).join('')}
              </div>
            </div>
          ` : ''}
          ${character.age ? `<div class="field field-always-visible"><div class="label">年龄</div><div>${escapeHtml(character.age)}</div></div>` : ''}
          ${character.identity ? `<div class="field field-always-visible"><div class="label">身份/职业</div><div>${escapeHtml(character.identity)}</div></div>` : ''}
          ${character.personality ? `<div class="field field-always-visible"><div class="label">性格</div><div style="font-size: 12px; line-height: 1.4;">${escapeHtml(character.personality.slice(0, 100))}${character.personality.length > 100 ? '...' : ''}</div></div>` : ''}
          ${character.behavior ? `<div class="field field-always-visible"><div class="label">行为习惯</div><div style="font-size: 12px; line-height: 1.4;">${escapeHtml(character.behavior.slice(0, 100))}${character.behavior.length > 100 ? '...' : ''}</div></div>` : ''}
          ${character.other_info ? `<div class="field field-always-visible"><div class="label">其他信息</div><div style="font-size: 12px; line-height: 1.4;">${escapeHtml(character.other_info.slice(0, 100))}${character.other_info.length > 100 ? '...' : ''}</div></div>` : ''}
          ${character.default_voice ? `
            <div class="field field-always-visible">
              <div class="label">参考音频</div>
              <audio controls style="width: 100%; height: 32px; border-radius: 4px;" src="${escapeHtml(character.default_voice)}" preload="none"></audio>
            </div>
          ` : ''}
          ${characterAudioListHtml()}
          <div class="field field-collapsible">
            <button class="mini-btn character-download-btn" type="button" data-img-url="${escapeHtml(character.reference_image)}" style="width: 100%;">下载图片</button>
          </div>
          <div class="field field-collapsible btn-row">
            <button class="mini-btn character-edit-btn" type="button">编辑</button>
          </div>
        </div>
        <div class="port output" data-port="output" title="输出"></div>
        <div class="port output voice-output-port" data-port="voice" data-i18n="character_voice_output_port:title" title="${window.t ? window.t('character_voice_output_port') : '音色输出'}"></div>
      `;

      // 添加调试按钮
      addDebugButtonToNode(el, node);

      renderCharacterAudioList(el, node);
      bindCharacterAudioEvents(el, node);

      canvasEl.appendChild(el);

      // 绑定事件
      const headerEl = el.querySelector('.node-header');
      const deleteBtn = el.querySelector('[data-action="delete"]');
      const editBtn = el.querySelector('.character-edit-btn');
      const outputPort = el.querySelector('.port.output');
      const voiceOutputPort = el.querySelector('.port.voice-output-port');

      deleteBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        removeNode(id);
      });

      // 图片点击放大事件
      const characterImg = el.querySelector('.character-preview-img');
      if (characterImg) {
        characterImg.addEventListener('click', (e) => {
          e.stopPropagation();
          openImageModal(character.reference_image, `角色: ${character.name}`);
        });
      }

      // 多服装参考图点击放大事件
      const multiImgList = el.querySelectorAll('.character-multi-preview-img');
      multiImgList.forEach((img) => {
        img.addEventListener('click', (e) => {
          e.stopPropagation();
          const imgUrl = img.dataset.refImg;
          const imgLabel = img.dataset.refLabel || '服装';
          openImageModal(imgUrl, `角色: ${character.name} - ${imgLabel}`);
        });
      });

      // 下载图片按钮事件
      const downloadImgBtn = el.querySelector('.character-download-btn');
      if (downloadImgBtn) {
        downloadImgBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          const imgUrl = downloadImgBtn.dataset.imgUrl;
          if (imgUrl) {
            downloadImage(imgUrl, `${character.name || '角色'}.png`);
          }
        });
      }

      editBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        openCharacterEditModal(id, character);
      });

      el.addEventListener('mousedown', (e) => {
        if(e.target.classList.contains('port')) return;
        e.stopPropagation();
        setSelected(id);
      });

      headerEl.addEventListener('mousedown', (e) => {
        if(e.target.classList.contains('port')) return;
        e.preventDefault();
        e.stopPropagation();
        // 如果节点不在选中列表中，才调用setSelected（这会清空其他选中）
        if(!state.selectedNodeIds.includes(id)){
          setSelected(id);
        }
        initNodeDrag(id, e.clientX, e.clientY);
      });

      if(outputPort) {
        outputPort.addEventListener('mousedown', (e) => {
          e.preventDefault();
          e.stopPropagation();
          state.connecting = { fromId: id, startX: e.clientX, startY: e.clientY };
          canvasEl.style.cursor = 'crosshair';
        });
      }
      if(voiceOutputPort) {
        voiceOutputPort.addEventListener('mousedown', (e) => {
          e.preventDefault();
          e.stopPropagation();
          state.connecting = { fromId: id, startX: e.clientX, startY: e.clientY, fromPort: 'voice' };
          canvasEl.style.cursor = 'crosshair';
        });
      }
      
      setSelected(id);
      showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_cc2707c269b9") : "角色已添加"), 'success');
      safeAutoSave();
      return id;
    }
    
    // 带数据创建场景节点（用于恢复工作流）
    function createLocationNodeWithData(nodeData) {
      const savedNextNodeId = state.nextNodeId;
      state.nextNodeId = nodeData.id;

      const id = state.nextNodeId++;
      const node = {
        id,
        type: 'location',
        title: nodeData.title || nodeData.data.name,
        x: nodeData.x,
        y: nodeData.y,
        data: nodeData.data
      };
      state.nodes.push(node);

      const el = document.createElement('div');
      el.className = 'node';
      el.dataset.nodeId = String(id);
      el.style.left = node.x + 'px';
      el.style.top = node.y + 'px';

      const location = nodeData.data;
      // 确保 reference_images 是数组
      if (location.reference_images && typeof location.reference_images === 'string') {
        try {
          location.reference_images = JSON.parse(location.reference_images);
        } catch (e) {
          location.reference_images = [];
        }
      }
      el.innerHTML = `
        <div class="node-header">
          <div class="node-title"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="vertical-align: middle; margin-right: 4px;"><path d="M12 2C8.13 2 5 5.13 5 9C5 14.25 12 22 12 22C12 22 19 14.25 19 9C19 5.13 15.87 2 12 2Z"/><circle cx="12" cy="9" r="2.5"/></svg>场景: ${escapeHtml(location.name)}</div>
          <div style="display: flex; gap: 4px;">
            <button class="icon-btn" data-action="edit" title="编辑" style="background: #3b82f6; color: white;">✎</button>
            <button class="icon-btn" data-action="delete" title="删除">×</button>
          </div>
        </div>
        <div class="node-body">
          ${location.reference_image ? `
            <div class="field">
              <div class="label">参考图</div>
              <img src="${escapeHtml(location.reference_image)}" class="preview location-preview-img" style="width: 100%; height: auto; border-radius: 8px; cursor: zoom-in;" />
              <div style="display: flex; gap: 8px; margin-top: 8px;">
                <button class="mini-btn location-download-btn" type="button" data-img-url="${escapeHtml(location.reference_image)}">下载图片</button>
              </div>
            </div>
          ` : ''}
          ${location.reference_images && Array.isArray(location.reference_images) && location.reference_images.length > 0 ? `
            <div class="field">
              <div class="label">多角度参考图</div>
              <div style="display: flex; flex-wrap: wrap; gap: 4px;">
                ${location.reference_images.map((img, idx) => `
                  <img src="${escapeHtml(img.url)}" class="preview location-multi-preview-img" data-ref-img="${escapeHtml(img.url)}" data-ref-label="${escapeHtml(img.angle || img.label || '角度')}" style="width: 48px; height: 48px; object-fit: cover; border-radius: 4px; cursor: zoom-in;" />
                `).join('')}
              </div>
            </div>
          ` : ''}
          ${location.description ? `<div class="field"><div class="label">描述</div><div style="font-size: 12px; line-height: 1.4;">${escapeHtml(location.description)}</div></div>` : ''}
        </div>
        <div class="port output" data-port="output" title="输出"></div>
      `;
      
      // 添加调试按钮
      addDebugButtonToNode(el, node);
      
      canvasEl.appendChild(el);
      
      // 绑定事件
      const headerEl = el.querySelector('.node-header');
      const editBtn = el.querySelector('[data-action="edit"]');
      const deleteBtn = el.querySelector('[data-action="delete"]');
      const outputPort = el.querySelector('.port.output');
      
      editBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        openEditLocationModal(location.id);
      });
      
      // 图片点击放大事件
      const locationImg = el.querySelector('.location-preview-img');
      if (locationImg) {
        locationImg.addEventListener('click', (e) => {
          e.stopPropagation();
          openImageModal(location.reference_image, `场景: ${location.name}`);
        });
      }
      
      // 下载图片按钮事件
      const downloadImgBtn = el.querySelector('.location-download-btn');
      if (downloadImgBtn) {
        downloadImgBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          const imgUrl = downloadImgBtn.dataset.imgUrl;
          if (imgUrl) {
            downloadImage(imgUrl, `${location.name || '场景'}.png`);
          }
        });
      }

      // 多角度参考图点击放大
      const multiImgList = el.querySelectorAll('.location-multi-preview-img');
      multiImgList.forEach(img => {
        img.addEventListener('click', (e) => {
          e.stopPropagation();
          const imgUrl = img.dataset.refImg;
          const imgLabel = img.dataset.refLabel;
          openImageModal(imgUrl, imgLabel || '角度参考图');
        });
      });

      deleteBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        removeNode(id);
      });
      
      el.addEventListener('mousedown', (e) => {
        if(e.target.classList.contains('port')) return;
        e.stopPropagation();
        setSelected(id);
      });
      
      headerEl.addEventListener('mousedown', (e) => {
        if(e.target.classList.contains('port')) return;
        e.preventDefault();
        e.stopPropagation();
        // 如果节点不在选中列表中，才调用setSelected（这会清空其他选中）
        if(!state.selectedNodeIds.includes(id)){
          setSelected(id);
        }
        initNodeDrag(id, e.clientX, e.clientY);
      });
      
      if(outputPort) {
        outputPort.addEventListener('mousedown', (e) => {
          e.preventDefault();
          e.stopPropagation();
          state.connecting = { fromId: id, startX: e.clientX, startY: e.clientY };
          canvasEl.style.cursor = 'crosshair';
        });
      }
      
      state.nextNodeId = Math.max(savedNextNodeId, nodeData.id + 1);
    }
    
    // 创建场景节点
    function createLocationNode(location) {
      const id = state.nextNodeId++;
      const viewportPos = getViewportNodePosition();
      const x = viewportPos.x;
      const y = viewportPos.y;

      // 确保 reference_images 是数组
      if (location.reference_images && typeof location.reference_images === 'string') {
        try {
          location.reference_images = JSON.parse(location.reference_images);
        } catch (e) {
          location.reference_images = [];
        }
      }

      const node = {
        id,
        type: 'location',
        title: location.name,
        x,
        y,
        data: location
      };
      state.nodes.push(node);

      const el = document.createElement('div');
      el.className = 'node';
      el.dataset.nodeId = String(id);
      el.style.left = node.x + 'px';
      el.style.top = node.y + 'px';

      el.innerHTML = `
        <div class="node-header">
          <div class="node-title"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="vertical-align: middle; margin-right: 4px;"><path d="M12 2C8.13 2 5 5.13 5 9C5 14.25 12 22 12 22C12 22 19 14.25 19 9C19 5.13 15.87 2 12 2Z"/><circle cx="12" cy="9" r="2.5"/></svg>场景: ${escapeHtml(location.name)}</div>
          <div style="display: flex; gap: 4px;">
            <button class="icon-btn" data-action="edit" title="编辑" style="background: #3b82f6; color: white;">✎</button>
            <button class="icon-btn" data-action="delete" title="删除">×</button>
          </div>
        </div>
        <div class="node-body">
          ${location.reference_image ? `
            <div class="field">
              <div class="label">参考图</div>
              <img src="${escapeHtml(location.reference_image)}" class="preview location-preview-img" style="width: 100%; height: auto; border-radius: 8px; cursor: zoom-in;" />
              <div style="display: flex; gap: 8px; margin-top: 8px;">
                <button class="mini-btn location-download-btn" type="button" data-img-url="${escapeHtml(location.reference_image)}">下载图片</button>
              </div>
            </div>
          ` : ''}
          ${location.reference_images && Array.isArray(location.reference_images) && location.reference_images.length > 0 ? `
            <div class="field">
              <div class="label">多角度参考图</div>
              <div style="display: flex; flex-wrap: wrap; gap: 4px;">
                ${location.reference_images.map((img, idx) => `
                  <img src="${escapeHtml(img.url)}" class="preview location-multi-preview-img" data-ref-img="${escapeHtml(img.url)}" data-ref-label="${escapeHtml(img.angle || img.label || '角度')}" style="width: 48px; height: 48px; object-fit: cover; border-radius: 4px; cursor: zoom-in;" />
                `).join('')}
              </div>
            </div>
          ` : ''}
          ${location.description ? `<div class="field"><div class="label">描述</div><div style="font-size: 12px; line-height: 1.4;">${escapeHtml(location.description)}</div></div>` : ''}
        </div>
        <div class="port output" data-port="output" title="输出"></div>
      `;

      // 添加调试按钮
      addDebugButtonToNode(el, node);
      
      canvasEl.appendChild(el);
      
      // 绑定事件
      const headerEl = el.querySelector('.node-header');
      const editBtn = el.querySelector('[data-action="edit"]');
      const deleteBtn = el.querySelector('[data-action="delete"]');
      const outputPort = el.querySelector('.port.output');
      
      editBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        openEditLocationModal(location.id);
      });
      
      // 图片点击放大事件
      const locationImg = el.querySelector('.location-preview-img');
      if (locationImg) {
        locationImg.addEventListener('click', (e) => {
          e.stopPropagation();
          openImageModal(location.reference_image, `场景: ${location.name}`);
        });
      }
      
      // 下载图片按钮事件
      const downloadImgBtn = el.querySelector('.location-download-btn');
      if (downloadImgBtn) {
        downloadImgBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          const imgUrl = downloadImgBtn.dataset.imgUrl;
          if (imgUrl) {
            downloadImage(imgUrl, `${location.name || '场景'}.png`);
          }
        });
      }

      // 多角度参考图点击放大
      const multiImgList = el.querySelectorAll('.location-multi-preview-img');
      multiImgList.forEach(img => {
        img.addEventListener('click', (e) => {
          e.stopPropagation();
          const imgUrl = img.dataset.refImg;
          const imgLabel = img.dataset.refLabel;
          openImageModal(imgUrl, imgLabel || '角度参考图');
        });
      });

      deleteBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        removeNode(id);
      });
      
      el.addEventListener('mousedown', (e) => {
        if(e.target.classList.contains('port')) return;
        e.stopPropagation();
        setSelected(id);
      });
      
      headerEl.addEventListener('mousedown', (e) => {
        if(e.target.classList.contains('port')) return;
        e.preventDefault();
        e.stopPropagation();
        // 如果节点不在选中列表中，才调用setSelected（这会清空其他选中）
        if(!state.selectedNodeIds.includes(id)){
          setSelected(id);
        }
        initNodeDrag(id, e.clientX, e.clientY);
      });
      
      if(outputPort) {
        outputPort.addEventListener('mousedown', (e) => {
          e.preventDefault();
          e.stopPropagation();
          state.connecting = { fromId: id, startX: e.clientX, startY: e.clientY };
          canvasEl.style.cursor = 'crosshair';
        });
      }
      
      setSelected(id);
      showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_b02c70c24561") : "场景已添加"), 'success');
      safeAutoSave();
      return id;
    }
    
    function getPropsNodeBodyHtml(props) {
      return `
        ${props.reference_image ? `
          <div class="field">
            <div class="label">参考图</div>
            <img src="${escapeHtml(props.reference_image)}" class="preview props-preview-img" style="width: 100%; height: auto; border-radius: 8px; cursor: zoom-in;" />
            <div style="display: flex; gap: 8px; margin-top: 8px;">
              <button class="mini-btn props-download-btn" type="button" data-img-url="${escapeHtml(props.reference_image)}">下载图片</button>
            </div>
          </div>
        ` : ''}
        ${props.content ? `<div class="field"><div class="label">描述</div><div style="font-size: 12px; line-height: 1.4;">${escapeHtml(props.content)}</div></div>` : ''}
        ${props.other_info ? `<div class="field"><div class="label">其他信息</div><div style="font-size: 12px; line-height: 1.4;">${escapeHtml(props.other_info)}</div></div>` : ''}
      `;
    }

    // 创建道具节点
    function createPropsNode(props) {
      const id = state.nextNodeId++;
      const viewportPos = getViewportNodePosition();
      const x = viewportPos.x;
      const y = viewportPos.y;
      
      const node = {
        id,
        type: 'props',
        title: props.name,
        x,
        y,
        data: props
      };
      state.nodes.push(node);
      
      const el = document.createElement('div');
      el.className = 'node';
      el.dataset.nodeId = String(id);
      el.style.left = node.x + 'px';
      el.style.top = node.y + 'px';
      
      el.innerHTML = `
        <div class="node-header">
          <div class="node-title"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="vertical-align: middle; margin-right: 4px;"><rect x="4" y="4" width="16" height="16" rx="2"/><path d="M9 9L15 15M15 9L9 15" stroke-linecap="round"/></svg>道具: ${escapeHtml(props.name)}</div>
          <div style="display: flex; gap: 4px;">
            <button class="icon-btn" data-action="edit" title="编辑" style="background: #3b82f6; color: white;">✎</button>
            <button class="icon-btn" data-action="delete" title="删除">×</button>
          </div>
        </div>
        <div class="node-body">
          ${getPropsNodeBodyHtml(props)}
        </div>
        <div class="port output" data-port="output" title="输出"></div>
      `;
      
      // 添加调试按钮
      addDebugButtonToNode(el, node);
      
      canvasEl.appendChild(el);
      
      // 绑定事件
      const headerEl = el.querySelector('.node-header');
      const editBtn = el.querySelector('[data-action="edit"]');
      const deleteBtn = el.querySelector('[data-action="delete"]');
      const outputPort = el.querySelector('.port.output');
      
      if (editBtn) {
        editBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          openEditPropsModal(id, props);
        });
      }

      // 图片点击放大事件
      const propsImg = el.querySelector('.props-preview-img');
      if (propsImg) {
        propsImg.addEventListener('click', (e) => {
          e.stopPropagation();
          openImageModal(props.reference_image, `道具: ${props.name}`);
        });
      }

      // 下载图片按钮事件
      const downloadImgBtn = el.querySelector('.props-download-btn');
      if (downloadImgBtn) {
        downloadImgBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          const imgUrl = downloadImgBtn.dataset.imgUrl;
          if (imgUrl) {
            downloadImage(imgUrl, `${props.name || '道具'}.png`);
          }
        });
      }

      deleteBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        removeNode(id);
      });
      
      el.addEventListener('mousedown', (e) => {
        if(e.target.classList.contains('port')) return;
        e.stopPropagation();
        setSelected(id);
      });
      
      headerEl.addEventListener('mousedown', (e) => {
        if(e.target.classList.contains('port')) return;
        e.preventDefault();
        e.stopPropagation();
        if(!state.selectedNodeIds.includes(id)){
          setSelected(id);
        }
        initNodeDrag(id, e.clientX, e.clientY);
      });
      
      if(outputPort) {
        outputPort.addEventListener('mousedown', (e) => {
          e.preventDefault();
          e.stopPropagation();
          state.connecting = { fromId: id, startX: e.clientX, startY: e.clientY };
          canvasEl.style.cursor = 'crosshair';
        });
      }
      
      setSelected(id);
      showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_f88d56bea8cf") : "道具已添加"), 'success');
      safeAutoSave();
      return id;
    }
    
    // 带数据创建道具节点（用于恢复工作流）
    function createPropsNodeWithData(nodeData) {
      const savedNextNodeId = state.nextNodeId;
      state.nextNodeId = nodeData.id;
      
      const id = state.nextNodeId++;
      const node = {
        id,
        type: 'props',
        title: nodeData.title || nodeData.data.name,
        x: nodeData.x,
        y: nodeData.y,
        data: nodeData.data
      };
      state.nodes.push(node);
      
      const el = document.createElement('div');
      el.className = 'node';
      el.dataset.nodeId = String(id);
      el.style.left = node.x + 'px';
      el.style.top = node.y + 'px';

      const props = nodeData.data;
      el.innerHTML = `
        <div class="node-header">
          <div class="node-title"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="vertical-align: middle; margin-right: 4px;"><rect x="4" y="4" width="16" height="16" rx="2"/><path d="M9 9L15 15M15 9L9 15" stroke-linecap="round"/></svg>道具: ${escapeHtml(props.name)}</div>
          <div style="display: flex; gap: 4px;">
            <button class="icon-btn" data-action="edit" title="编辑" style="background: #3b82f6; color: white;">✎</button>
            <button class="icon-btn" data-action="delete" title="删除">×</button>
          </div>
        </div>
        <div class="node-body">
          ${getPropsNodeBodyHtml(props)}
        </div>
        <div class="port output" data-port="output" title="输出"></div>
      `;
      
      canvasEl.appendChild(el);
      
      state.nextNodeId = Math.max(savedNextNodeId, nodeData.id + 1);
      
      // 绑定事件
      const headerEl = el.querySelector('.node-header');
      const editBtn = el.querySelector('[data-action="edit"]');
      const deleteBtn = el.querySelector('[data-action="delete"]');
      const outputPort = el.querySelector('.port.output');

      if (editBtn) {
        editBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          openEditPropsModal(id, props);
        });
      }

      // 图片点击放大事件
      const propsImg = el.querySelector('.props-preview-img');
      if (propsImg) {
        propsImg.addEventListener('click', (e) => {
          e.stopPropagation();
          openImageModal(props.reference_image, `道具: ${props.name}`);
        });
      }

      // 下载图片按钮事件
      const downloadImgBtn = el.querySelector('.props-download-btn');
      if (downloadImgBtn) {
        downloadImgBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          const imgUrl = downloadImgBtn.dataset.imgUrl;
          if (imgUrl) {
            downloadImage(imgUrl, `${props.name || '道具'}.png`);
          }
        });
      }

      deleteBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        removeNode(id);
      });
      
      el.addEventListener('mousedown', (e) => {
        if(e.target.classList.contains('port')) return;
        e.stopPropagation();
        setSelected(id);
      });
      
      headerEl.addEventListener('mousedown', (e) => {
        if(e.target.classList.contains('port')) return;
        e.preventDefault();
        e.stopPropagation();
        if(!state.selectedNodeIds.includes(id)){
          setSelected(id);
        }
        initNodeDrag(id, e.clientX, e.clientY);
      });
      
      if(outputPort) {
        outputPort.addEventListener('mousedown', (e) => {
          e.preventDefault();
          e.stopPropagation();
          state.connecting = { fromId: id, startX: e.clientX, startY: e.clientY };
          canvasEl.style.cursor = 'crosshair';
        });
      }
    }
    
    // 角色模态框事件
    document.getElementById('characterModalClose').addEventListener('click', () => {
      document.getElementById('characterModal').classList.remove('show');
    });
    
    document.getElementById('characterWorldSelect').addEventListener('change', (e) => {
      loadCharacters(e.target.value);
    });
    
    document.getElementById('characterSearchInput').addEventListener('input', (e) => {
      const worldId = document.getElementById('characterWorldSelect').value;
      if (worldId) {
        loadCharacters(worldId, e.target.value);
      }
    });
    
    // 场景模态框事件
    document.getElementById('locationModalClose').addEventListener('click', () => {
      document.getElementById('locationModal').classList.remove('show');
    });
    
    let locationSearchTimer = null;
    document.getElementById('locationWorldSelect').addEventListener('change', (e) => {
      clearTimeout(locationSearchTimer);
      const keyword = document.getElementById('locationSearchInput')?.value || '';
      loadLocations(e.target.value, keyword);
    });
    
    document.getElementById('locationSearchInput').addEventListener('input', (e) => {
      const keyword = e.target.value;
      clearTimeout(locationSearchTimer);
      locationSearchTimer = setTimeout(() => {
        const worldId = document.getElementById('locationWorldSelect').value;
        if (worldId) {
          loadLocations(worldId, keyword);
        }
      }, 300);
    });
    
    // 道具模态框事件
    document.getElementById('propsModalClose').addEventListener('click', () => {
      document.getElementById('propsModal').classList.remove('show');
    });
    
    document.getElementById('propsWorldSelect').addEventListener('change', (e) => {
      loadProps(e.target.value);
    });
    
    document.getElementById('propsSearchInput').addEventListener('input', (e) => {
      const worldId = document.getElementById('propsWorldSelect').value;
      if (worldId) {
        loadProps(worldId, e.target.value);
      }
    });
    
    // 点击模态框背景关闭
    document.getElementById('characterModal').addEventListener('click', (e) => {
      if (e.target.id === 'characterModal') {
        document.getElementById('characterModal').classList.remove('show');
      }
    });
    
    document.getElementById('locationModal').addEventListener('click', (e) => {
      if (e.target.id === 'locationModal') {
        document.getElementById('locationModal').classList.remove('show');
      }
    });
    
    document.getElementById('propsModal').addEventListener('click', (e) => {
      if (e.target.id === 'propsModal') {
        document.getElementById('propsModal').classList.remove('show');
      }
    });
    
    // ========== 创建世界功能 ==========

    let currentWorldSelectElement = null; // 记录当前是从哪个下拉框打开的创建世界

    // 在「创建世界」模态框名称输入框下方显示行内错误，并标红/聚焦输入框
    function showWorldFormError(message) {
      const nameInput = document.getElementById('createWorldNameInput');
      const errorEl = document.getElementById('createWorldError');
      if (errorEl) {
        errorEl.textContent = message || '创建失败';
        errorEl.style.display = 'block';
      }
      if (nameInput) {
        nameInput.style.borderColor = '#ef4444';
        nameInput.focus();
      }
    }

    // 清除「创建世界」模态框的行内错误，并恢复输入框样式
    function clearWorldFormError() {
      const nameInput = document.getElementById('createWorldNameInput');
      const errorEl = document.getElementById('createWorldError');
      if (errorEl && errorEl.style.display !== 'none') {
        errorEl.style.display = 'none';
        errorEl.textContent = '';
      }
      if (nameInput) {
        nameInput.style.borderColor = '';
      }
    }

    // 打开创建世界模态框
    function openCreateWorldModal(selectElement) {
      currentWorldSelectElement = selectElement;
      document.getElementById('createWorldNameInput').value = '';
      document.getElementById('createWorldDescInput').value = '';
      clearWorldFormError();
      document.getElementById('createWorldModal').classList.add('show');
    }

    // 创建世界
    async function createWorld() {
      const nameInput = document.getElementById('createWorldNameInput');
      const descInput = document.getElementById('createWorldDescInput');
      const saveBtn = document.getElementById('createWorldSaveBtn');

      const name = nameInput.value.trim();
      if (!name) {
        showWorldFormError('请输入世界名称');
        return;
      }

      clearWorldFormError();
      saveBtn.disabled = true;
      saveBtn.textContent = '创建中...';

      try {
        const response = await fetch('/api/worlds', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'Authorization': localStorage.getItem('auth_token') || '',
            'X-User-Id': localStorage.getItem('user_id') || '1'
          },
          body: JSON.stringify({
            name: name,
            description: descInput.value.trim() || null
          })
        });

        const result = await response.json().catch(() => ({}));

        if (result.code === 0 && result.data) {
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_e4fedad74ecc") : "世界创建成功"), 'success');

          // 关闭创建世界模态框
          const modalEl = document.getElementById('createWorldModal');
          modalEl.classList.remove('show');
          modalEl.dispatchEvent(new Event('worldCreateSuccess', { bubbles: true }));

          // 重新加载世界列表
          if (currentWorldSelectElement) {
            await loadWorldsToSelect(currentWorldSelectElement);
            // 自动选中新创建的世界
            currentWorldSelectElement.value = result.data.id;

            // 触发change事件以加载对应的角色或场景列表
            const event = new Event('change');
            currentWorldSelectElement.dispatchEvent(event);
          }

          // 同时更新左上角的世界选择器（如果从左上角创建的）
          if (typeof onWorldCreated === 'function') {
            await onWorldCreated(result.data.id);
          }
        } else {
          // 后端业务错误（含重名）直接透传 message，并在输入框下方行内展示
          showWorldFormError(result.message || '创建失败，请稍后重试');
        }
      } catch (error) {
        console.error('创建世界失败:', error);
        showWorldFormError(error && error.message ? error.message : '网络异常，创建世界失败');
      } finally {
        saveBtn.disabled = false;
        saveBtn.textContent = '创建';
      }
    }
    
    // 创建世界按钮事件
    document.getElementById('characterCreateWorldBtn').addEventListener('click', () => {
      openCreateWorldModal(document.getElementById('characterWorldSelect'));
    });
    
    document.getElementById('locationCreateWorldBtn').addEventListener('click', () => {
      openCreateWorldModal(document.getElementById('locationWorldSelect'));
    });
    
    document.getElementById('propsCreateWorldBtn').addEventListener('click', () => {
      openCreateWorldModal(document.getElementById('propsWorldSelect'));
    });
    
    // 创建世界模态框事件
    document.getElementById('createWorldModalClose').addEventListener('click', () => {
      document.getElementById('createWorldModal').classList.remove('show');
    });
    
    document.getElementById('createWorldCancelBtn').addEventListener('click', () => {
      document.getElementById('createWorldModal').classList.remove('show');
    });
    
    document.getElementById('createWorldSaveBtn').addEventListener('click', () => {
      createWorld();
    });
    
    // 点击模态框背景关闭
    document.getElementById('createWorldModal').addEventListener('click', (e) => {
      if (e.target.id === 'createWorldModal') {
        document.getElementById('createWorldModal').classList.remove('show');
      }
    });
    
    // 回车键创建世界
    document.getElementById('createWorldNameInput').addEventListener('keypress', (e) => {
      if (e.key === 'Enter') {
        createWorld();
      }
    });

    // 用户修正输入后，及时清除之前的行内错误（避免红框/红字残留）
    document.getElementById('createWorldNameInput').addEventListener('input', () => {
      clearWorldFormError();
    });
    
    // ========== 创建角色功能 ==========
    
    // 打开创建角色模态框
    function openCreateCharacterModal() {
      const worldId = document.getElementById('characterWorldSelect').value;
      if (!worldId) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_ce2ee7f3c3a3") : "请先选择世界"), 'error');
        return;
      }
      
      document.getElementById('createCharacterNameInput').value = '';
      document.getElementById('createCharacterAgeInput').value = '';
      document.getElementById('createCharacterIdentityInput').value = '';
      document.getElementById('createCharacterPersonalityInput').value = '';
      document.getElementById('createCharacterBehaviorInput').value = '';
      document.getElementById('createCharacterOtherInfoInput').value = '';
      document.getElementById('createCharacterImageInput').value = '';
      document.getElementById('createCharacterVoiceInput').value = '';

      // 重置多服装参考图
      window._pendingMultiImages = [];
      const multiImageList = document.getElementById('createCharacterMultiImageList');
      if (multiImageList) multiImageList.innerHTML = '';
      const multiImageFile = document.getElementById('createCharacterMultiImageFile');
      if (multiImageFile) multiImageFile.value = '';
      const multiImageLabel = document.getElementById('createCharacterMultiImageLabel');
      if (multiImageLabel) multiImageLabel.value = '';

      // 重置音频预览
      const voicePreview = document.getElementById('createCharacterVoicePreview');
      const voicePreviewAudio = document.getElementById('createCharacterVoicePreviewAudio');
      voicePreviewAudio.src = '';
      voicePreview.style.display = 'none';
      
      document.getElementById('createCharacterModal').classList.add('show');
    }
    
    // 创建角色
    async function createCharacter() {
      const worldId = document.getElementById('characterWorldSelect').value;
      const nameInput = document.getElementById('createCharacterNameInput');
      const ageInput = document.getElementById('createCharacterAgeInput');
      const identityInput = document.getElementById('createCharacterIdentityInput');
      const personalityInput = document.getElementById('createCharacterPersonalityInput');
      const behaviorInput = document.getElementById('createCharacterBehaviorInput');
      const otherInfoInput = document.getElementById('createCharacterOtherInfoInput');
      const imageInput = document.getElementById('createCharacterImageInput');
      const voiceInput = document.getElementById('createCharacterVoiceInput');
      const saveBtn = document.getElementById('createCharacterSaveBtn');
      
      const name = nameInput.value.trim();
      if (!name) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_089ccdbcd684") : "请输入角色名称"), 'error');
        nameInput.focus();
        return;
      }
      
      // 验证图片文件大小
      if (imageInput.files.length > 0) {
        const maxSize = uploadConfig.max_image_size_mb * 1024 * 1024;
        if (imageInput.files[0].size > maxSize) {
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_c6912536f2c9", { value0: uploadConfig.max_image_size_mb }) : `图片文件不能超过${uploadConfig.max_image_size_mb}MB`), 'error');
          imageInput.value = '';
          return;
        }
      }
      
      saveBtn.disabled = true;
      saveBtn.textContent = '创建中...';
      
      try {
        const formData = new FormData();
        formData.append('world_id', worldId);
        formData.append('name', name);
        if (ageInput.value.trim()) formData.append('age', ageInput.value.trim());
        if (identityInput.value.trim()) formData.append('identity', identityInput.value.trim());
        if (personalityInput.value.trim()) formData.append('personality', personalityInput.value.trim());
        if (behaviorInput.value.trim()) formData.append('behavior', behaviorInput.value.trim());
        if (otherInfoInput.value.trim()) formData.append('other_info', otherInfoInput.value.trim());
        if (imageInput.files.length > 0) formData.append('reference_image', imageInput.files[0]);
        if (voiceInput.files.length > 0) formData.append('default_voice', voiceInput.files[0]);

        // 添加多服装参考图
        const multiImageList = document.getElementById('createCharacterMultiImageList');
        const multiImageItems = multiImageList.querySelectorAll('[data-multi-image]');
        const multiLabels = [];
        const multiFiles = [];
        multiImageItems.forEach(item => {
          const file = item._file;
          const label = item.dataset.label || '服装';
          if (file) {
            multiFiles.push(file);
            multiLabels.push(label);
          }
        });
        if (multiFiles.length > 0) {
          formData.append('reference_images_labels', JSON.stringify(multiLabels));
          multiFiles.forEach(file => {
            formData.append('reference_images_files', file);
          });
        }

        const response = await fetch('/api/characters', {
          method: 'POST',
          headers: {
            'Authorization': localStorage.getItem('auth_token') || '',
            'X-User-Id': localStorage.getItem('user_id') || '1'
          },
          body: formData
        });
        
        const result = await response.json();
        
        if (result.code === 0 && result.data) {
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_d85c5f567281") : "角色创建成功"), 'success');
          
          document.getElementById('createCharacterModal').classList.remove('show');
          
          loadCharacters(worldId);
        } else {
          showToast(result.message || (typeof window !== 'undefined' && window.t ? window.t("legacy_7e6a71efbf63") : "创建失败"), 'error');
        }
      } catch (error) {
        console.error('创建角色失败:', error);
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_4e29312694e6") : "创建角色失败"), 'error');
      } finally {
        saveBtn.disabled = false;
        saveBtn.textContent = '创建';
      }
    }
    
    // 创建角色按钮事件
    document.getElementById('createCharacterBtn').addEventListener('click', () => {
      openCreateCharacterModal();
    });
    
    // 创建角色模态框事件
    document.getElementById('createCharacterModalClose').addEventListener('click', () => {
      document.getElementById('createCharacterModal').classList.remove('show');
    });
    
    document.getElementById('createCharacterCancelBtn').addEventListener('click', () => {
      document.getElementById('createCharacterModal').classList.remove('show');
    });
    
    document.getElementById('createCharacterSaveBtn').addEventListener('click', () => {
      createCharacter();
    });

    document.getElementById('createCharacterModal').addEventListener('click', (e) => {
      if (e.target.id === 'createCharacterModal') {
        document.getElementById('createCharacterModal').classList.remove('show');
      }
    });

    // 多服装图片添加按钮事件
    document.getElementById('createCharacterMultiImageAddBtn').addEventListener('click', () => {
      const fileInput = document.getElementById('createCharacterMultiImageFile');
      const labelInput = document.getElementById('createCharacterMultiImageLabel');
      const listEl = document.getElementById('createCharacterMultiImageList');

      if (!fileInput.files || !fileInput.files[0]) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_35fc560913c0") : "请选择图片文件"), 'error');
        return;
      }
      const file = fileInput.files[0];
      const maxSize = uploadConfig.max_image_size_mb * 1024 * 1024;
      if (file.size > maxSize) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_1ecca18fc83f", { value0: maxSize / 1024 / 1024 }) : `图片不能超过${maxSize / 1024 / 1024}MB`), 'error');
        return;
      }

      const label = labelInput.value.trim() || '默认';
      const reader = new FileReader();
      reader.onload = (e) => {
        const imgWrapper = document.createElement('div');
        imgWrapper.dataset.multiImage = '';
        imgWrapper.dataset.label = label;
        imgWrapper._file = file;
        imgWrapper.style.cssText = 'position:relative;width:80px;height:80px;border-radius:8px;overflow:hidden;border:1px solid #d1d5db;';
        // 浏览器 <img> 不解码 TIFF：tif 用占位块，提交时后端归一化为 PNG
        const previewBody = (window.isTiffFile && window.isTiffFile(file))
          ? (window.tiffPlaceholderHtml ? window.tiffPlaceholderHtml(file.name) : '')
          : `<img src="${e.target.result}" style="width:100%;height:100%;object-fit:cover;" />`;
        imgWrapper.innerHTML = `
          ${previewBody}
          <div style="position:absolute;bottom:0;left:0;right:0;background:rgba(0,0,0,0.7);color:white;font-size:10px;padding:2px 6px;text-align:center;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(label)}</div>
          <button type="button" style="position:absolute;top:2px;right:2px;background:rgba(239,68,68,0.8);border:none;border-radius:50%;width:20px;height:20px;cursor:pointer;color:white;font-size:12px;line-height:20px;" title="删除">&times;</button>
        `;
        imgWrapper.querySelector('button').addEventListener('click', () => {
          imgWrapper.remove();
        });
        listEl.appendChild(imgWrapper);
      }
      reader.readAsDataURL(file);
      fileInput.value = '';
      labelInput.value = '';
    });
    
    // 创建角色音频文件选择预览
    document.getElementById('createCharacterVoiceInput').addEventListener('change', async (e) => {
      const file = e.target.files[0];
      const voicePreview = document.getElementById('createCharacterVoicePreview');
      const voicePreviewAudio = document.getElementById('createCharacterVoicePreviewAudio');
      const voiceInput = e.target;
      
      if (file) {
        // 验证文件大小（统一读后端下发的生效值，不写死 10MB）
        const maxAudioMb = uploadConfig.max_audio_size_mb;
        const maxSize = maxAudioMb * 1024 * 1024;
        if(file.size > maxSize){
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_8a41c869cf63", { value0: maxAudioMb }) : `音频文件不能超过${maxAudioMb}MB`), 'error');
          voiceInput.value = '';
          voicePreviewAudio.src = '';
          voicePreview.style.display = 'none';
          return;
        }
        
        // 显示音频预览（不再验证时长，后端会自动裁剪）
        const url = URL.createObjectURL(file);
        const audio = new Audio();
        
        audio.addEventListener('loadedmetadata', () => {
          voicePreviewAudio.src = url;
          voicePreview.style.display = 'block';
          
          // 裁剪阈值读后端下发值（server-config.character_voice_max_duration），未取到配置时不提示
          const maxDuration = Number(uploadConfig.character_voice_max_duration);
          if(Number.isFinite(maxDuration) && maxDuration > 0 && audio.duration > maxDuration){
            showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_e1f09f827f12", { value0: audio.duration.toFixed(1), value1: maxDuration }) : `音频时长为${audio.duration.toFixed(1)}秒，上传后将自动裁剪至${maxDuration}秒`), 'info');
          }
        });
        
        audio.addEventListener('error', () => {
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_515cc3538e8f") : "无法读取音频文件"), 'error');
          voiceInput.value = '';
          voicePreviewAudio.src = '';
          voicePreview.style.display = 'none';
          URL.revokeObjectURL(url);
        });
        
        audio.src = url;
      } else {
        voicePreviewAudio.src = '';
        voicePreview.style.display = 'none';
      }
    });
    
    // 创建角色 - 如何获取参考音频指南链接
    document.getElementById('createCharacterVoiceGuideLink').addEventListener('click', (e) => {
      e.preventDefault();
      window.open('/reference_audio_guide.html', '_blank');
    });
    
    // 编辑角色音频文件选择预览
    document.getElementById('editCharacterVoiceInput').addEventListener('change', async (e) => {
      updateCanvasVoiceDescBtnState();
      const file = e.target.files[0];
      const voicePreview = document.getElementById('editCharacterVoicePreview');
      const voicePreviewAudio = document.getElementById('editCharacterVoicePreviewAudio');
      const voiceInput = e.target;
      
      if (file) {
        // 验证文件大小（统一读后端下发的生效值，不写死 10MB）
        const maxAudioMb = uploadConfig.max_audio_size_mb;
        const maxSize = maxAudioMb * 1024 * 1024;
        if(file.size > maxSize){
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_8a41c869cf63", { value0: maxAudioMb }) : `音频文件不能超过${maxAudioMb}MB`), 'error');
          voiceInput.value = '';
          // 恢复原始音频
          const characterId = currentEditingCharacterNodeId;
          if (characterId) {
            const node = state.nodes.find(n => n.id === characterId);
            if (node && node.data && node.data.default_voice) {
              voicePreviewAudio.src = node.data.default_voice;
              voicePreview.style.display = 'block';
              return;
            }
          }
          voicePreviewAudio.src = '';
          voicePreview.style.display = 'none';
          return;
        }
        
        // 显示音频预览（不再验证时长，后端会自动裁剪）
        const url = URL.createObjectURL(file);
        const audio = new Audio();
        
        audio.addEventListener('loadedmetadata', () => {
          voicePreviewAudio.src = url;
          voicePreview.style.display = 'block';
          
          // 裁剪阈值读后端下发值（server-config.character_voice_max_duration），未取到配置时不提示
          const maxDuration = Number(uploadConfig.character_voice_max_duration);
          if(Number.isFinite(maxDuration) && maxDuration > 0 && audio.duration > maxDuration){
            showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_e1f09f827f12", { value0: audio.duration.toFixed(1), value1: maxDuration }) : `音频时长为${audio.duration.toFixed(1)}秒，上传后将自动裁剪至${maxDuration}秒`), 'info');
          }
        });
        
        audio.addEventListener('error', () => {
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_515cc3538e8f") : "无法读取音频文件"), 'error');
          voiceInput.value = '';
          URL.revokeObjectURL(url);
          // 恢复原始音频
          const characterId = currentEditingCharacterNodeId;
          if (characterId) {
            const node = state.nodes.find(n => n.id === characterId);
            if (node && node.data && node.data.default_voice) {
              voicePreviewAudio.src = node.data.default_voice;
              voicePreview.style.display = 'block';
              return;
            }
          }
          voicePreviewAudio.src = '';
          voicePreview.style.display = 'none';
        });
        
        audio.src = url;
      } else {
        // 如果清空文件，检查是否有原始音频
        const characterId = currentEditingCharacterNodeId;
        if (characterId) {
          const node = state.nodes.find(n => n.id === characterId);
          if (node && node.data && node.data.default_voice) {
            voicePreviewAudio.src = node.data.default_voice;
            voicePreview.style.display = 'block';
            return;
          }
        }
        voicePreviewAudio.src = '';
        voicePreview.style.display = 'none';
      }
    });
    
    // 编辑角色 - 如何获取参考音频指南链接
    document.getElementById('editCharacterVoiceGuideLink').addEventListener('click', (e) => {
      e.preventDefault();
      window.open('/reference_audio_guide.html', '_blank');
    });
    
    // ========== 创建场景功能 ==========
    
    // 打开创建场景模态框
    async function openCreateLocationModal() {
      const worldId = document.getElementById('locationWorldSelect').value;
      if (!worldId) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_ce2ee7f3c3a3") : "请先选择世界"), 'error');
        return;
      }
      
      document.getElementById('createLocationNameInput').value = '';
      document.getElementById('createLocationParentSelect').value = '';
      document.getElementById('createLocationDescInput').value = '';
      document.getElementById('createLocationImageInput').value = '';

      // 重置多角度参考图
      const multiImageList = document.getElementById('createLocationMultiImageList');
      if (multiImageList) multiImageList.innerHTML = '';

      // 加载父场景列表
      await loadParentLocationOptions(worldId);
      
      document.getElementById('createLocationModal').classList.add('show');
    }
    
    // 加载父场景选项
    async function loadParentLocationOptions(worldId) {
      const parentSelect = document.getElementById('createLocationParentSelect');
      parentSelect.innerHTML = '<option value="">无（顶层场景）</option>';
      
      try {
        const response = await fetch(`/api/locations?world_id=${worldId}&page=1&page_size=100`, {
          headers: {
            'Authorization': localStorage.getItem('auth_token') || '',
            'X-User-Id': localStorage.getItem('user_id') || '1'
          }
        });
        
        const result = await response.json();
        if (result.code === 0 && result.data && result.data.data) {
          result.data.data.forEach(location => {
            const option = document.createElement('option');
            option.value = location.id;
            option.textContent = location.name;
            parentSelect.appendChild(option);
          });
        }
      } catch (error) {
        console.error('加载父场景列表失败:', error);
      }
    }
    
    // 创建场景
    async function createLocation() {
      const worldId = document.getElementById('locationWorldSelect').value;
      const nameInput = document.getElementById('createLocationNameInput');
      const parentSelect = document.getElementById('createLocationParentSelect');
      const descInput = document.getElementById('createLocationDescInput');
      const imageInput = document.getElementById('createLocationImageInput');
      const saveBtn = document.getElementById('createLocationSaveBtn');
      
      const name = nameInput.value.trim();
      if (!name) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_6ee935a6956c") : "请输入场景名称"), 'error');
        nameInput.focus();
        return;
      }
      
      // 验证图片文件大小
      if (imageInput.files.length > 0) {
        const maxSize = uploadConfig.max_image_size_mb * 1024 * 1024;
        if (imageInput.files[0].size > maxSize) {
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_c6912536f2c9", { value0: uploadConfig.max_image_size_mb }) : `图片文件不能超过${uploadConfig.max_image_size_mb}MB`), 'error');
          imageInput.value = '';
          return;
        }
      }
      
      saveBtn.disabled = true;
      saveBtn.textContent = '创建中...';
      
      try {
        const formData = new FormData();
        formData.append('world_id', worldId);
        formData.append('name', name);
        
        // 添加父场景ID（如果选择了）
        const parentId = parentSelect.value;
        if (parentId) {
          formData.append('parent_id', parentId);
        }
        
        if (descInput.value.trim()) formData.append('description', descInput.value.trim());
        if (imageInput.files.length > 0) formData.append('reference_image', imageInput.files[0]);

        // 添加多角度参考图
        const multiImageList = document.getElementById('createLocationMultiImageList');
        const multiImageItems = multiImageList.querySelectorAll('[data-multi-location-image]');
        const multiLabels = [];
        const multiAngles = [];
        const multiFiles = [];
        multiImageItems.forEach(item => {
          const file = item._file;
          if (file) {
            multiLabels.push(item.dataset.label || '');
            multiAngles.push(item.dataset.angle || 'front');
            multiFiles.push(file);
          }
        });
        if (multiFiles.length > 0) {
          formData.append('reference_images_labels', JSON.stringify(multiLabels));
          formData.append('reference_images_angles', JSON.stringify(multiAngles));
          multiFiles.forEach(file => {
            formData.append('reference_images_files', file);
          });
        }

        const response = await fetch('/api/locations', {
          method: 'POST',
          headers: {
            'Authorization': localStorage.getItem('auth_token') || '',
            'X-User-Id': localStorage.getItem('user_id') || '1'
          },
          body: formData
        });
        
        const result = await response.json();
        
        if (result.code === 0 && result.data) {
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_0899f0b8bfd3") : "场景创建成功"), 'success');
          
          const modalEl = document.getElementById('createLocationModal');
          modalEl.classList.remove('show');
          modalEl.dispatchEvent(new Event('locationCreateSuccess', { bubbles: true }));
          
          loadLocations(worldId);
        } else {
          showToast(result.message || (typeof window !== 'undefined' && window.t ? window.t("legacy_7e6a71efbf63") : "创建失败"), 'error');
        }
      } catch (error) {
        console.error('创建场景失败:', error);
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_af2db4f59e1e") : "创建场景失败"), 'error');
      } finally {
        saveBtn.disabled = false;
        saveBtn.textContent = '创建';
      }
    }
    
    // ========== 创建道具功能 ==========
    
    // 打开创建道具模态框
    async function openCreatePropsModal() {
      const worldId = document.getElementById('propsWorldSelect').value;
      if (!worldId) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_ce2ee7f3c3a3") : "请先选择世界"), 'error');
        return;
      }
      
      document.getElementById('createPropsNameInput').value = '';
      document.getElementById('createPropsContentInput').value = '';
      document.getElementById('createPropsOtherInfoInput').value = '';
      document.getElementById('createPropsImageInput').value = '';
      
      document.getElementById('createPropsModal').classList.add('show');
    }
    
    // 创建道具
    async function createPropsItem() {
      const worldId = document.getElementById('propsWorldSelect').value;
      const nameInput = document.getElementById('createPropsNameInput');
      const contentInput = document.getElementById('createPropsContentInput');
      const otherInfoInput = document.getElementById('createPropsOtherInfoInput');
      const imageInput = document.getElementById('createPropsImageInput');
      const saveBtn = document.getElementById('createPropsSaveBtn');
      
      const name = nameInput.value.trim();
      if (!name) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_0a4c1ff9c251") : "请输入道具名称"), 'error');
        nameInput.focus();
        return;
      }
      
      // 验证图片文件大小
      if (imageInput.files.length > 0) {
        const maxSize = uploadConfig.max_image_size_mb * 1024 * 1024;
        if (imageInput.files[0].size > maxSize) {
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_c6912536f2c9", { value0: uploadConfig.max_image_size_mb }) : `图片文件不能超过${uploadConfig.max_image_size_mb}MB`), 'error');
          imageInput.value = '';
          return;
        }
      }
      
      saveBtn.disabled = true;
      saveBtn.textContent = '创建中...';
      
      try {
        const formData = new FormData();
        formData.append('world_id', worldId);
        formData.append('name', name);
        
        if (contentInput.value.trim()) formData.append('content', contentInput.value.trim());
        if (otherInfoInput.value.trim()) formData.append('other_info', otherInfoInput.value.trim());
        if (imageInput.files.length > 0) formData.append('reference_image', imageInput.files[0]);
        
        const response = await fetch('/api/props', {
          method: 'POST',
          headers: {
            'Authorization': localStorage.getItem('auth_token') || '',
            'X-User-Id': localStorage.getItem('user_id') || '1'
          },
          body: formData
        });
        
        const result = await response.json();
        
        if (result.code === 0 && result.data) {
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_9fe3fb1a99d8") : "道具创建成功"), 'success');
          
          const modalEl = document.getElementById('createPropsModal');
          modalEl.classList.remove('show');
          
          loadProps(worldId);
        } else {
          showToast(result.message || (typeof window !== 'undefined' && window.t ? window.t("legacy_7e6a71efbf63") : "创建失败"), 'error');
        }
      } catch (error) {
        console.error('创建道具失败:', error);
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_a59a8e82717b") : "创建道具失败"), 'error');
      } finally {
        saveBtn.disabled = false;
        saveBtn.textContent = '创建';
      }
    }
    
    // ========== 编辑道具功能 ==========
    
    let currentEditingPropsNodeId = null;

    function openEditPropsModal(nodeId, props) {
      if (!props || !props.id) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_7c182dd6185e") : "无法获取道具信息"), 'error');
        return;
      }

      currentEditingPropsNodeId = nodeId;

      document.getElementById('editPropsId').value = props.id;
      document.getElementById('editPropsNameInput').value = props.name || '';
      document.getElementById('editPropsContentInput').value = props.content || '';
      document.getElementById('editPropsOtherInfoInput').value = props.other_info || '';
      document.getElementById('editPropsImageInput').value = '';

      const contentCountEl = document.getElementById('editPropsContentCount');
      if (contentCountEl) {
        contentCountEl.textContent = (props.content || '').length;
      }

      const imagePreview = document.getElementById('editPropsImagePreview');
      const imagePreviewImg = document.getElementById('editPropsImagePreviewImg');
      if (props.reference_image) {
        imagePreviewImg.src = props.reference_image;
        imagePreview.style.display = 'block';
      } else {
        imagePreview.style.display = 'none';
      }

      document.getElementById('editPropsModal').classList.add('show');
    }

    async function savePropsEdit() {
      const nameInput = document.getElementById('editPropsNameInput');
      const contentInput = document.getElementById('editPropsContentInput');
      const otherInfoInput = document.getElementById('editPropsOtherInfoInput');
      const imageInput = document.getElementById('editPropsImageInput');
      const saveBtn = document.getElementById('editPropsSaveBtn');

      const name = nameInput.value.trim();
      if (!name) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_0a4c1ff9c251") : "请输入道具名称"), 'error');
        nameInput.focus();
        return;
      }

      if (!currentEditingPropsNodeId) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_63bad7c2250d") : "未选择道具节点"), 'error');
        return;
      }

      const node = state.nodes.find(n => n.id === currentEditingPropsNodeId);
      if (!node || !node.data || !node.data.id) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_4b0bb0659975") : "找不到道具信息"), 'error');
        return;
      }

      const propsId = node.data.id;

      // 验证图片文件大小
      if (imageInput.files.length > 0) {
        const maxSize = uploadConfig.max_image_size_mb * 1024 * 1024;
        if (imageInput.files[0].size > maxSize) {
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_c6912536f2c9", { value0: uploadConfig.max_image_size_mb }) : `图片文件不能超过${uploadConfig.max_image_size_mb}MB`), 'error');
          imageInput.value = '';
          return;
        }
      }

      saveBtn.disabled = true;
      saveBtn.textContent = '保存中...';

      try {
        const formData = new FormData();
        formData.append('name', name);
        if (contentInput.value.trim()) formData.append('content', contentInput.value.trim());
        if (otherInfoInput.value.trim()) formData.append('other_info', otherInfoInput.value.trim());
        if (imageInput.files.length > 0) formData.append('reference_image', imageInput.files[0]);

        const response = await fetch(`/api/props/${propsId}`, {
          method: 'PUT',
          headers: {
            'Authorization': localStorage.getItem('auth_token') || '',
            'X-User-Id': localStorage.getItem('user_id') || '1'
          },
          body: formData
        });

        const result = await response.json();

        if (result.code === 0 && result.data) {
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_af7b9c154f74") : "道具更新成功"), 'success');

          const updatedProps = result.data;
          Object.assign(node.data, updatedProps);
          node.title = updatedProps.name;

          const nodeEl = canvasEl.querySelector(`.node[data-node-id="${node.id}"]`);
          if (nodeEl) {
            const titleEl = nodeEl.querySelector('.node-title');
            if (titleEl) {
              titleEl.textContent = `道具: ${updatedProps.name || ''}`;
            }
            const bodyEl = nodeEl.querySelector('.node-body');
            if (bodyEl) {
              bodyEl.innerHTML = getPropsNodeBodyHtml(updatedProps);
            }
          }

          safeAutoSave();

          const propsModalWorld = document.getElementById('propsWorldSelect');
          if (propsModalWorld && propsModalWorld.value) {
            const keyword = document.getElementById('propsSearchInput')?.value || '';
            loadProps(propsModalWorld.value, keyword);
          }

          document.getElementById('editPropsModal').classList.remove('show');
          currentEditingPropsNodeId = null;
        } else {
          showToast(result.message || (typeof window !== 'undefined' && window.t ? window.t("legacy_ec99e5c45d64") : "更新失败"), 'error');
        }
      } catch (error) {
        console.error('更新道具失败:', error);
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_49e16342dbe3") : "更新道具失败"), 'error');
      } finally {
        saveBtn.disabled = false;
        saveBtn.textContent = '保存';
        imageInput.value = '';
      }
    }

    document.getElementById('editPropsModalClose').addEventListener('click', () => {
      document.getElementById('editPropsModal').classList.remove('show');
      currentEditingPropsNodeId = null;
    });

    document.getElementById('editPropsCancelBtn').addEventListener('click', () => {
      document.getElementById('editPropsModal').classList.remove('show');
      currentEditingPropsNodeId = null;
    });

    document.getElementById('editPropsSaveBtn').addEventListener('click', () => {
      savePropsEdit();
    });

    // 删除道具按钮
    document.getElementById('editPropsDeleteBtn').addEventListener('click', async () => {
      const propsId = document.getElementById('editPropsId').value;
      if (!propsId) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_7c182dd6185e") : "无法获取道具信息"), 'error');
        return;
      }

      if (!confirm((typeof window !== 'undefined' && window.t ? window.t("legacy_f860a77c9eaa") : "确定要删除这个道具吗？此操作不可撤销。"))) {
        return;
      }

      try {
        const response = await fetch(`/api/props/${propsId}`, {
          method: 'DELETE',
          headers: {
            'Authorization': localStorage.getItem('auth_token') || '',
            'X-User-Id': localStorage.getItem('user_id') || '1'
          }
        });

        const result = await response.json();

        if (result.code === 0) {
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_225ad2821bbb") : "道具删除成功"), 'success');
          document.getElementById('editPropsModal').classList.remove('show');
          currentEditingPropsNodeId = null;

          // 删除工作流中的道具节点
          const propsNodesToRemove = state.nodes.filter(n => n.type === 'props' && n.data.id == propsId);
          propsNodesToRemove.forEach(node => removeNode(node.id));

          // 刷新道具列表
          const worldSelect = document.getElementById('propsWorldSelect');
          if (worldSelect && worldSelect.value) {
            loadProps(worldSelect.value);
          }
        } else {
          showToast(result.message || (typeof window !== 'undefined' && window.t ? window.t("legacy_c228558cf257") : "删除失败"), 'error');
        }
      } catch (error) {
        console.error('删除道具失败:', error);
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_62f3beb9a534") : "删除道具失败"), 'error');
      }
    });

    document.getElementById('editPropsModal').addEventListener('click', (e) => {
      if (e.target.id === 'editPropsModal') {
        document.getElementById('editPropsModal').classList.remove('show');
        currentEditingPropsNodeId = null;
      }
    });

    // 删除场景按钮
    document.getElementById('editLocationDeleteBtn').addEventListener('click', async () => {
      const locationId = document.getElementById('editLocationId').value;
      if (!locationId) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_4be6ed5ce51f") : "无法获取场景信息"), 'error');
        return;
      }

      if (!confirm((typeof window !== 'undefined' && window.t ? window.t("legacy_571ddce95b28") : "确定要删除这个场景吗？此操作不可撤销。"))) {
        return;
      }

      try {
        const response = await fetch(`/api/locations/${locationId}`, {
          method: 'DELETE',
          headers: {
            'Authorization': localStorage.getItem('auth_token') || '',
            'X-User-Id': localStorage.getItem('user_id') || '1'
          }
        });

        const result = await response.json();

        if (result.code === 0) {
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_992e5b4b0a80") : "场景删除成功"), 'success');
          document.getElementById('editLocationModal').classList.remove('show');

          // 删除工作流中的场景节点
          const locationNodesToRemove = state.nodes.filter(n => n.type === 'location' && n.data.id == locationId);
          locationNodesToRemove.forEach(node => removeNode(node.id));

          // 刷新场景列表
          const worldSelect = document.getElementById('locationWorldSelect');
          if (worldSelect && worldSelect.value) {
            loadLocations(worldSelect.value);
          }
        } else {
          showToast(result.message || (typeof window !== 'undefined' && window.t ? window.t("legacy_c228558cf257") : "删除失败"), 'error');
        }
      } catch (error) {
        console.error('删除场景失败:', error);
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_008df573594b") : "删除场景失败"), 'error');
      }
    });

    // 删除角色按钮
    document.getElementById('editCharacterDeleteBtn').addEventListener('click', async () => {
      const characterId = document.getElementById('editCharacterId').value;
      if (!characterId) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_062d301b57a5") : "无法获取角色信息"), 'error');
        return;
      }

      if (!confirm((typeof window !== 'undefined' && window.t ? window.t("legacy_3813696df441") : "确定要删除这个角色吗？此操作不可撤销。"))) {
        return;
      }

      try {
        const response = await fetch(`/api/characters/${characterId}`, {
          method: 'DELETE',
          headers: {
            'Authorization': localStorage.getItem('auth_token') || '',
            'X-User-Id': localStorage.getItem('user_id') || '1'
          }
        });

        const result = await response.json();

        if (result.code === 0) {
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_f800e3dbf677") : "角色删除成功"), 'success');
          document.getElementById('editCharacterModal').classList.remove('show');
          currentEditingCharacterNodeId = null;

          // 删除工作流中的角色节点
          const characterNodesToRemove = state.nodes.filter(n => n.type === 'character' && n.data.id == characterId);
          characterNodesToRemove.forEach(node => removeNode(node.id));

          // 刷新角色列表（如果存在对应的世界选择器）
          const worldSelect = document.getElementById('characterWorldSelect');
          if (worldSelect && worldSelect.value) {
            loadCharacters(worldSelect.value);
          }
        } else {
          showToast(result.message || (typeof window !== 'undefined' && window.t ? window.t("legacy_c228558cf257") : "删除失败"), 'error');
        }
      } catch (error) {
        console.error('删除角色失败:', error);
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_f2c0e88cba67") : "删除角色失败"), 'error');
      }
    });

    const editPropsContentInput = document.getElementById('editPropsContentInput');
    const editPropsContentCount = document.getElementById('editPropsContentCount');
    if (editPropsContentInput && editPropsContentCount) {
      editPropsContentInput.addEventListener('input', () => {
        editPropsContentCount.textContent = editPropsContentInput.value.length;
      });
    }

    // 编辑场景功能
    async function openEditLocationModal(locationId) {
      const worldId = document.getElementById('locationWorldSelect').value;
      if (!worldId) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_ce2ee7f3c3a3") : "请先选择世界"), 'error');
        return;
      }
      
      try {
        // 获取场景详情
        const response = await fetch(`/api/locations?world_id=${worldId}&page=1&page_size=100`, {
          headers: {
            'Authorization': localStorage.getItem('auth_token') || '',
            'X-User-Id': localStorage.getItem('user_id') || '1'
          }
        });
        
        const result = await response.json();
        if (result.code === 0 && result.data && result.data.data) {
          const location = result.data.data.find(l => l.id == locationId);
          if (!location) {
            showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_3a881ba521e8") : "场景不存在"), 'error');
            return;
          }
          
          // 填充表单
          document.getElementById('editLocationId').value = location.id;
          document.getElementById('editLocationNameInput').value = location.name || '';
          document.getElementById('editLocationDescInput').value = location.description || '';
          document.getElementById('editLocationImageInput').value = '';
          
          // 更新字数统计
          const descCount = document.getElementById('editLocationDescCount');
          if (descCount) {
            descCount.textContent = (location.description || '').length;
          }
          
          // 加载父场景选项
          await loadEditParentLocationOptions(worldId, locationId, location.parent_id);

          // 加载多角度参考图
          const multiImageList = document.getElementById('editLocationMultiImageList');
          multiImageList.innerHTML = '';
          if (location.reference_images && Array.isArray(location.reference_images)) {
            location.reference_images.forEach((img, idx) => {
              const imgContainer = document.createElement('div');
              imgContainer.style.cssText = 'position: relative; display: inline-block;';
              imgContainer.innerHTML = `
                <img src="${escapeHtml(img.url)}" style="width: 48px; height: 48px; object-fit: cover; border-radius: 4px; border: 1px solid #d1d5db;" />
                <button type="button" class="remove-img-btn" data-img-url="${escapeHtml(img.url)}" style="position: absolute; top: -6px; right: -6px; width: 18px; height: 18px; border-radius: 50%; background: #ef4444; color: white; border: none; cursor: pointer; font-size: 12px; line-height: 18px; text-align: center;">×</button>
                ${img.angle ? `<div style="position: absolute; bottom: -18px; left: 50%; transform: translateX(-50%); font-size: 10px; color: #6b7280; white-space: nowrap;">${escapeHtml(img.angle)}</div>` : ''}
              `;
              imgContainer.querySelector('.remove-img-btn').addEventListener('click', () => {
                imgContainer.remove();
              });
              multiImageList.appendChild(imgContainer);
            });
          }

          document.getElementById('editLocationModal').classList.add('show');
        }
      } catch (error) {
        console.error('获取场景详情失败:', error);
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_49a1b2b86725") : "获取场景详情失败"), 'error');
      }
    }
    
    // 加载编辑时的父场景选项
    async function loadEditParentLocationOptions(worldId, currentLocationId, currentParentId) {
      const parentSelect = document.getElementById('editLocationParentSelect');
      parentSelect.innerHTML = '<option value="">无（顶层场景）</option>';
      
      try {
        const response = await fetch(`/api/locations?world_id=${worldId}&page=1&page_size=100`, {
          headers: {
            'Authorization': localStorage.getItem('auth_token') || '',
            'X-User-Id': localStorage.getItem('user_id') || '1'
          }
        });
        
        const result = await response.json();
        if (result.code === 0 && result.data && result.data.data) {
          result.data.data.forEach(location => {
            // 不能选择自己作为父场景
            if (location.id != currentLocationId) {
              const option = document.createElement('option');
              option.value = location.id;
              option.textContent = location.name;
              if (location.id == currentParentId) {
                option.selected = true;
              }
              parentSelect.appendChild(option);
            }
          });
        }
      } catch (error) {
        console.error('加载父场景列表失败:', error);
      }
    }
    
    // 更新场景
    async function updateLocation() {
      const locationId = document.getElementById('editLocationId').value;
      const nameInput = document.getElementById('editLocationNameInput');
      const parentSelect = document.getElementById('editLocationParentSelect');
      const descInput = document.getElementById('editLocationDescInput');
      const imageInput = document.getElementById('editLocationImageInput');
      const saveBtn = document.getElementById('editLocationSaveBtn');
      
      const name = nameInput.value.trim();
      if (!name) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_6ee935a6956c") : "请输入场景名称"), 'error');
        nameInput.focus();
        return;
      }
      
      // 验证图片文件大小
      if (imageInput.files.length > 0) {
        const maxSize = uploadConfig.max_image_size_mb * 1024 * 1024;
        if (imageInput.files[0].size > maxSize) {
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_c6912536f2c9", { value0: uploadConfig.max_image_size_mb }) : `图片文件不能超过${uploadConfig.max_image_size_mb}MB`), 'error');
          imageInput.value = '';
          return;
        }
      }
      
      saveBtn.disabled = true;
      saveBtn.textContent = '保存中...';
      
      try {
        const formData = new FormData();
        formData.append('name', name);
        
        const parentId = parentSelect.value;
        if (parentId) {
          formData.append('parent_id', parentId);
        }
        
        if (descInput.value.trim()) formData.append('description', descInput.value.trim());
        if (imageInput.files.length > 0) formData.append('reference_image', imageInput.files[0]);

        // 添加多角度参考图
        const multiImageList = document.getElementById('editLocationMultiImageList');
        const multiImageItems = multiImageList.querySelectorAll('[data-multi-location-image]');
        const existingImageUrls = [];
        const multiLabels = [];
        const multiAngles = [];
        const multiFiles = [];
        multiImageItems.forEach(item => {
          const file = item._file;
          if (file) {
            // 新添加的图片
            multiLabels.push(item.dataset.label || '');
            multiAngles.push(item.dataset.angle || 'front');
            multiFiles.push(file);
          }
        });
        // 收集已存在的图片URL（通过 remove-img-btn 按钮的 data-img-url）
        const removeBtns = multiImageList.querySelectorAll('.remove-img-btn');
        removeBtns.forEach(btn => {
          const url = btn.dataset.imgUrl;
          if (url) {
            existingImageUrls.push(url);
          }
        });
        if (multiFiles.length > 0 || existingImageUrls.length > 0) {
          formData.append('reference_images_labels', JSON.stringify(multiLabels));
          formData.append('reference_images_angles', JSON.stringify(multiAngles));
          formData.append('reference_images_existing_urls', JSON.stringify(existingImageUrls));
          multiFiles.forEach(file => {
            formData.append('reference_images_files', file);
          });
        }

        const response = await fetch(`/api/locations/${locationId}`, {
          method: 'PUT',
          headers: {
            'Authorization': localStorage.getItem('auth_token') || '',
            'X-User-Id': localStorage.getItem('user_id') || '1'
          },
          body: formData
        });
        
        const result = await response.json();
        
        if (result.code === 0) {
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_62af2efa277d") : "场景更新成功"), 'success');
          document.getElementById('editLocationModal').classList.remove('show');
          
          const worldId = document.getElementById('locationWorldSelect').value;
          loadLocations(worldId);
        } else {
          showToast(result.message || (typeof window !== 'undefined' && window.t ? window.t("legacy_ec99e5c45d64") : "更新失败"), 'error');
        }
      } catch (error) {
        console.error('更新场景失败:', error);
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_cbc47bf2cff6") : "更新场景失败"), 'error');
      } finally {
        saveBtn.disabled = false;
        saveBtn.textContent = '保存';
      }
    }
    
    // 编辑场景模态框事件
    document.getElementById('editLocationModalClose').addEventListener('click', () => {
      document.getElementById('editLocationModal').classList.remove('show');
    });
    
    document.getElementById('editLocationCancelBtn').addEventListener('click', () => {
      document.getElementById('editLocationModal').classList.remove('show');
    });
    
    document.getElementById('editLocationSaveBtn').addEventListener('click', () => {
      updateLocation();
    });
    
    document.getElementById('editLocationModal').addEventListener('click', (e) => {
      if (e.target.id === 'editLocationModal') {
        document.getElementById('editLocationModal').classList.remove('show');
      }
    });

    // 编辑场景多角度参考图添加按钮事件
    document.getElementById('editLocationMultiImageAddBtn').addEventListener('click', () => {
      const fileInput = document.getElementById('editLocationMultiImageFile');
      const angleSelect = document.getElementById('editLocationMultiImageAngle');
      const labelInput = document.getElementById('editLocationMultiImageLabel');
      const listEl = document.getElementById('editLocationMultiImageList');

      if (!fileInput.files || !fileInput.files[0]) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_35fc560913c0") : "请选择图片文件"), 'error');
        return;
      }
      const file = fileInput.files[0];
      const maxSize = uploadConfig.max_image_size_mb * 1024 * 1024;
      if (file.size > maxSize) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_1ecca18fc83f", { value0: maxSize / 1024 / 1024 }) : `图片不能超过${maxSize / 1024 / 1024}MB`), 'error');
        return;
      }

      const angle = angleSelect.value;
      let label = labelInput.value.trim();
      if (!label) {
        const angleLabels = { front: '正面', back: '背面', left: '左侧', right: '右侧', custom: '自定义' };
        label = angleLabels[angle] || angle;
      }

      const reader = new FileReader();
      reader.onload = (e) => {
        const imgWrapper = document.createElement('div');
        imgWrapper.dataset.multiLocationImage = '';
        imgWrapper.dataset.label = label;
        imgWrapper.dataset.angle = angle;
        imgWrapper._file = file;
        imgWrapper.style.cssText = 'position:relative;width:80px;height:80px;border-radius:8px;overflow:hidden;border:1px solid #d1d5db;';
        // 浏览器 <img> 不解码 TIFF：tif 用占位块，提交时后端归一化为 PNG
        const previewBody = (window.isTiffFile && window.isTiffFile(file))
          ? (window.tiffPlaceholderHtml ? window.tiffPlaceholderHtml(file.name) : '')
          : `<img src="${e.target.result}" style="width:100%;height:100%;object-fit:cover;" />`;
        imgWrapper.innerHTML = `
          ${previewBody}
          <div style="position:absolute;bottom:0;left:0;right:0;background:rgba(0,0,0,0.7);color:white;font-size:10px;padding:2px 6px;text-align:center;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(label)}</div>
          <button type="button" style="position:absolute;top:2px;right:2px;background:rgba(239,68,68,0.8);border:none;border-radius:50%;width:20px;height:20px;cursor:pointer;color:white;font-size:12px;line-height:20px;" title="删除">&times;</button>
        `;
        imgWrapper.querySelector('button').addEventListener('click', () => {
          imgWrapper.remove();
        });
        listEl.appendChild(imgWrapper);
      }
      reader.readAsDataURL(file);
      fileInput.value = '';
      labelInput.value = '';
    });

    // 场景描述字数统计
    const createDescInput = document.getElementById('createLocationDescInput');
    const createDescCount = document.getElementById('createLocationDescCount');
    if (createDescInput && createDescCount) {
      createDescInput.addEventListener('input', () => {
        createDescCount.textContent = createDescInput.value.length;
      });
    }
    
    const editDescInput = document.getElementById('editLocationDescInput');
    const editDescCount = document.getElementById('editLocationDescCount');
    if (editDescInput && editDescCount) {
      editDescInput.addEventListener('input', () => {
        editDescCount.textContent = editDescInput.value.length;
      });
    }
    
    // 创建场景按钮事件
    document.getElementById('createLocationBtn').addEventListener('click', () => {
      openCreateLocationModal();
    });
    
    // 创建场景模态框事件
    document.getElementById('createLocationModalClose').addEventListener('click', () => {
      document.getElementById('createLocationModal').classList.remove('show');
    });
    
    document.getElementById('createLocationCancelBtn').addEventListener('click', () => {
      document.getElementById('createLocationModal').classList.remove('show');
    });
    
    document.getElementById('createLocationSaveBtn').addEventListener('click', () => {
      createLocation();
    });
    
    document.getElementById('createLocationModal').addEventListener('click', (e) => {
      if (e.target.id === 'createLocationModal') {
        document.getElementById('createLocationModal').classList.remove('show');
      }
    });

    // 多角度参考图添加按钮事件
    document.getElementById('createLocationMultiImageAddBtn').addEventListener('click', () => {
      const fileInput = document.getElementById('createLocationMultiImageFile');
      const angleSelect = document.getElementById('createLocationMultiImageAngle');
      const labelInput = document.getElementById('createLocationMultiImageLabel');
      const listEl = document.getElementById('createLocationMultiImageList');

      if (!fileInput.files || !fileInput.files[0]) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_35fc560913c0") : "请选择图片文件"), 'error');
        return;
      }
      const file = fileInput.files[0];
      const maxSize = uploadConfig.max_image_size_mb * 1024 * 1024;
      if (file.size > maxSize) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_1ecca18fc83f", { value0: maxSize / 1024 / 1024 }) : `图片不能超过${maxSize / 1024 / 1024}MB`), 'error');
        return;
      }

      const angle = angleSelect.value;
      let label = labelInput.value.trim();
      if (!label) {
        const angleLabels = { front: '正面', back: '背面', left: '左侧', right: '右侧', custom: '自定义' };
        label = angleLabels[angle] || angle;
      }

      const reader = new FileReader();
      reader.onload = (e) => {
        const imgWrapper = document.createElement('div');
        imgWrapper.dataset.multiLocationImage = '';
        imgWrapper.dataset.label = label;
        imgWrapper.dataset.angle = angle;
        imgWrapper._file = file;
        imgWrapper.style.cssText = 'position:relative;width:80px;height:80px;border-radius:8px;overflow:hidden;border:1px solid #d1d5db;';
        // 浏览器 <img> 不解码 TIFF：tif 用占位块，提交时后端归一化为 PNG
        const previewBody = (window.isTiffFile && window.isTiffFile(file))
          ? (window.tiffPlaceholderHtml ? window.tiffPlaceholderHtml(file.name) : '')
          : `<img src="${e.target.result}" style="width:100%;height:100%;object-fit:cover;" />`;
        imgWrapper.innerHTML = `
          ${previewBody}
          <div style="position:absolute;bottom:0;left:0;right:0;background:rgba(0,0,0,0.7);color:white;font-size:10px;padding:2px 6px;text-align:center;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(label)}</div>
          <button type="button" style="position:absolute;top:2px;right:2px;background:rgba(239,68,68,0.8);border:none;border-radius:50%;width:20px;height:20px;cursor:pointer;color:white;font-size:12px;line-height:20px;" title="删除">&times;</button>
        `;
        imgWrapper.querySelector('button').addEventListener('click', () => {
          imgWrapper.remove();
        });
        listEl.appendChild(imgWrapper);
      }
      reader.readAsDataURL(file);
      fileInput.value = '';
      labelInput.value = '';
    });

    // 创建道具按钮事件
    document.getElementById('createPropsBtn').addEventListener('click', () => {
      openCreatePropsModal();
    });
    
    // 创建道具模态框事件
    document.getElementById('createPropsModalClose').addEventListener('click', () => {
      document.getElementById('createPropsModal').classList.remove('show');
    });
    
    document.getElementById('createPropsCancelBtn').addEventListener('click', () => {
      document.getElementById('createPropsModal').classList.remove('show');
    });
    
    document.getElementById('createPropsSaveBtn').addEventListener('click', () => {
      createPropsItem();
    });
    
    document.getElementById('createPropsModal').addEventListener('click', (e) => {
      if (e.target.id === 'createPropsModal') {
        document.getElementById('createPropsModal').classList.remove('show');
      }
    });

    // ========== 编辑角色功能 ==========
    
    let currentEditingCharacterNodeId = null;
    
    // 打开角色编辑模态框
    function openCharacterEditModal(nodeId, character) {
      currentEditingCharacterNodeId = nodeId;

      document.getElementById('editCharacterId').value = character.id || '';
      document.getElementById('editCharacterNameInput').value = character.name || '';
      document.getElementById('editCharacterAgeInput').value = character.age || '';
      document.getElementById('editCharacterIdentityInput').value = character.identity || '';
      document.getElementById('editCharacterPersonalityInput').value = character.personality || '';
      document.getElementById('editCharacterBehaviorInput').value = character.behavior || '';
      document.getElementById('editCharacterOtherInfoInput').value = character.other_info || '';
      document.getElementById('editCharacterVoiceDescInput').value = character.voice_desc || '';
      updateCanvasVoiceDescBtnState();
      
      // 重置文件输入框，防止上一个角色的文件名残留
      document.getElementById('editCharacterImageInput').value = '';
      document.getElementById('editCharacterVoiceInput').value = '';
      
      const imagePreview = document.getElementById('editCharacterImagePreview');
      const imagePreviewImg = document.getElementById('editCharacterImagePreviewImg');
      if (character.reference_image) {
        imagePreviewImg.src = character.reference_image;
        imagePreview.style.display = 'block';
      } else {
        imagePreview.style.display = 'none';
      }
      
      const voicePreview = document.getElementById('editCharacterVoicePreview');
      const voicePreviewAudio = document.getElementById('editCharacterVoicePreviewAudio');
      if (character.default_voice) {
        voicePreviewAudio.src = character.default_voice;
        voicePreview.style.display = 'block';
      } else {
        voicePreview.style.display = 'none';
      }

      // 加载多服装参考图
      const multiImageList = document.getElementById('editCharacterMultiImageList');
      multiImageList.innerHTML = '';
      if (character.reference_images && Array.isArray(character.reference_images)) {
        character.reference_images.forEach((img, idx) => {
          const imgContainer = document.createElement('div');
          imgContainer.style.cssText = 'position: relative; display: inline-block;';
          imgContainer.innerHTML = `
            <img src="${escapeHtml(img.url)}" style="width: 48px; height: 48px; object-fit: cover; border-radius: 4px; border: 1px solid #d1d5db;" />
            <button type="button" class="remove-img-btn" data-img-url="${escapeHtml(img.url)}" style="position: absolute; top: -6px; right: -6px; width: 18px; height: 18px; border-radius: 50%; background: #ef4444; color: white; border: none; cursor: pointer; font-size: 12px; line-height: 18px; text-align: center;">×</button>
            ${img.label ? `<div style="position: absolute; bottom: -18px; left: 50%; transform: translateX(-50%); font-size: 10px; color: #6b7280; white-space: nowrap;">${escapeHtml(img.label)}</div>` : ''}
          `;
          imgContainer.querySelector('.remove-img-btn').addEventListener('click', () => {
            imgContainer.remove();
          });
          multiImageList.appendChild(imgContainer);
        });
      }

      document.getElementById('editCharacterModal').classList.add('show');
    }

    // 音色描述「自动生成」按钮状态：有参考音频（已存 URL 或新选文件）才可点
    // （指纹与音频同源，音频是声音的最终事实）
    function updateCanvasVoiceDescBtnState() {
      const voiceInput = document.getElementById('editCharacterVoiceInput');
      const btn = document.getElementById('editCharacterVoiceDescBtn');
      if (!btn || !voiceInput) return;
      const node = state.nodes.find(n => n.id === currentEditingCharacterNodeId);
      const hasVoice = !!(voiceInput.value || (node && node.data && node.data.default_voice));
      btn.disabled = !hasVoice;
    }

    // 按角色人设自动生成声学音色描述（与 script_writer 共用后端接口与口径）。
    // 只回填输入框，随「保存」按钮经 /api/characters/update 落库；用户可手改。
    async function generateCanvasCharacterVoiceDesc() {
      const characterName = document.getElementById('editCharacterNameInput').value.trim();
      if (!characterName) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_089ccdbcd684") : "请输入角色名称"), 'error');
        return;
      }
      const voiceInput = document.getElementById('editCharacterVoiceInput');
      const node = state.nodes.find(n => n.id === currentEditingCharacterNodeId);
      const hasExistingVoice = !!(node && node.data && node.data.default_voice);
      if (!voiceInput.value && !hasExistingVoice) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_7b1f9433ae91") : "请先上传参考音频，音色描述跟随参考音频生成"), 'error');
        return;
      }
      const btn = document.getElementById('editCharacterVoiceDescBtn');
      const originalText = btn.textContent;
      btn.disabled = true;
      btn.textContent = '生成中...';
      try {
        const authToken = getAuthToken();
        const userId = getUserId();
        // 表单值优先（用户可能改了还没保存），节点数据兜底补 appearance 等表单没有的字段
        const characterData = Object.assign({}, (node && node.data) || {}, {
          name: characterName,
          age: document.getElementById('editCharacterAgeInput').value.trim(),
          identity: document.getElementById('editCharacterIdentityInput').value.trim(),
          personality: document.getElementById('editCharacterPersonalityInput').value.trim(),
          behavior: document.getElementById('editCharacterBehaviorInput').value.trim(),
          other_info: document.getElementById('editCharacterOtherInfoInput').value.trim(),
        });
        const response = await fetch('/api/script-writer/characters/voice-desc', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'Authorization': 'Bearer ' + authToken,
            'X-User-Id': userId
          },
          body: JSON.stringify({
            user_id: userId,
            world_id: (node && node.data && node.data.world_id) || null,
            character_id: (node && node.data && node.data.id) || null,
            character_name: characterName,
            character_data: characterData
          })
        });
        const data = await response.json();
        if (!data.success) throw new Error(data.error || '生成失败');
        document.getElementById('editCharacterVoiceDescInput').value = data.voice_desc || '';
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_502f90b1d07b") : "音色描述已生成，可手动修改后保存"), 'success');
      } catch (error) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_3854b238f74a") : "生成音色描述失败: ") + error.message, 'error');
      } finally {
        btn.textContent = originalText;
        updateCanvasVoiceDescBtnState();
      }
    }
    
    // 保存角色编辑
    async function saveCharacterEdit() {
      const nameInput = document.getElementById('editCharacterNameInput');
      const ageInput = document.getElementById('editCharacterAgeInput');
      const identityInput = document.getElementById('editCharacterIdentityInput');
      const personalityInput = document.getElementById('editCharacterPersonalityInput');
      const behaviorInput = document.getElementById('editCharacterBehaviorInput');
      const otherInfoInput = document.getElementById('editCharacterOtherInfoInput');
      const voiceDescInput = document.getElementById('editCharacterVoiceDescInput');
      const imageInput = document.getElementById('editCharacterImageInput');
      const voiceInput = document.getElementById('editCharacterVoiceInput');
      const saveBtn = document.getElementById('editCharacterSaveBtn');
      
      const name = nameInput.value.trim();
      if (!name) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_089ccdbcd684") : "请输入角色名称"), 'error');
        nameInput.focus();
        return;
      }
      
      const node = state.nodes.find(n => n.id === currentEditingCharacterNodeId);
      if (!node || !node.data || !node.data.id) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_984ad8c73650") : "找不到角色信息"), 'error');
        return;
      }
      
      // 验证图片文件大小
      if (imageInput.files.length > 0) {
        const maxSize = uploadConfig.max_image_size_mb * 1024 * 1024;
        if (imageInput.files[0].size > maxSize) {
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_c6912536f2c9", { value0: uploadConfig.max_image_size_mb }) : `图片文件不能超过${uploadConfig.max_image_size_mb}MB`), 'error');
          imageInput.value = '';
          return;
        }
      }
      
      saveBtn.disabled = true;
      saveBtn.textContent = '保存中...';
      
      try {
        const formData = new FormData();
        formData.append('character_id', node.data.id);
        formData.append('name', name);
        if (ageInput.value.trim()) formData.append('age', ageInput.value.trim());
        if (identityInput.value.trim()) formData.append('identity', identityInput.value.trim());
        if (personalityInput.value.trim()) formData.append('personality', personalityInput.value.trim());
        if (behaviorInput.value.trim()) formData.append('behavior', behaviorInput.value.trim());
        if (otherInfoInput.value.trim()) formData.append('other_info', otherInfoInput.value.trim());
        // 音色指纹：节点快照自带该字段时保持全量提交（空串=用户主动清除），与编辑表单语义一致；
        // 旧节点快照无该字段（音色指纹功能上线前创建）且输入框为空时不提交，
        // 避免空串把库里已生成的指纹误清成 NULL
        if (Object.prototype.hasOwnProperty.call(node.data, 'voice_desc') || voiceDescInput.value.trim()) {
          formData.append('voice_desc', voiceDescInput.value.trim());
        }
        if (imageInput.files.length > 0) formData.append('reference_image', imageInput.files[0]);
        if (voiceInput.files.length > 0) formData.append('default_voice', voiceInput.files[0]);

        // 添加多服装参考图
        const multiImageList = document.getElementById('editCharacterMultiImageList');
        const multiImageItems = multiImageList.querySelectorAll('[data-multi-image]');
        const existingImageUrls = [];
        const multiLabels = [];
        const multiFiles = [];
        multiImageItems.forEach(item => {
          const file = item._file;
          if (file) {
            // 新添加的图片
            multiLabels.push(item.dataset.label || '服装');
            multiFiles.push(file);
          }
        });
        // 收集已存在的图片URL（通过 remove-img-btn 按钮的 data-img-url）
        const removeBtns = multiImageList.querySelectorAll('.remove-img-btn');
        removeBtns.forEach(btn => {
          const url = btn.dataset.imgUrl;
          if (url) {
            existingImageUrls.push(url);
          }
        });
        if (multiFiles.length > 0 || existingImageUrls.length > 0) {
          formData.append('reference_images_labels', JSON.stringify(multiLabels));
          formData.append('reference_images_existing_urls', JSON.stringify(existingImageUrls));
          multiFiles.forEach(file => {
            formData.append('reference_images_files', file);
          });
        }

        const response = await fetch('/api/characters/update', {
          method: 'POST',
          headers: {
            'Authorization': localStorage.getItem('auth_token') || '',
            'X-User-Id': localStorage.getItem('user_id') || '1'
          },
          body: formData
        });
        
        const result = await response.json();
        
        if (result.code === 0) {
          showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_c621f4f3765a") : "角色更新成功"), 'success');
          // 角色音频是画布本地数据（服务端角色表无此字段），整体替换 data 时须保留
          result.data.audios = (node.data && Array.isArray(node.data.audios)) ? node.data.audios : [];
          node.data = result.data;
          node.title = result.data.name;
          
          // 保存节点ID，因为稍后会清空 currentEditingCharacterNodeId
          const savedNodeId = currentEditingCharacterNodeId;
          
          // 完全重新渲染节点以显示所有更新的字段
          const el = canvasEl.querySelector(`.node[data-node-id="${savedNodeId}"]`);
          if (el) {
            const character = result.data;
            const nodeBody = el.querySelector('.node-body');
            if (nodeBody) {
              // 重新生成节点内容
              nodeBody.innerHTML = `
                ${character.reference_image ? `
                  <div class="field field-always-visible">
                    <div class="label">参考图</div>
                    <img src="${escapeHtml(character.reference_image)}" class="preview" style="width: 100%; height: auto; border-radius: 8px; cursor: zoom-in;" />
                  </div>
                ` : ''}
                ${character.reference_images && Array.isArray(character.reference_images) && character.reference_images.length > 0 ? `
                  <div class="field field-always-visible">
                    <div class="label">多服装参考图</div>
                    <div style="display: flex; flex-wrap: wrap; gap: 4px;">
                      ${character.reference_images.map((img, idx) => `
                        <img src="${escapeHtml(img.url)}" class="preview character-multi-preview-img" data-ref-img="${escapeHtml(img.url)}" data-ref-label="${escapeHtml(img.label || '服装')}" style="width: 48px; height: 48px; object-fit: cover; border-radius: 4px; cursor: zoom-in;" />
                      `).join('')}
                    </div>
                  </div>
                ` : ''}
                ${character.age ? `<div class="field field-always-visible"><div class="label">年龄</div><div>${escapeHtml(character.age)}</div></div>` : ''}
                ${character.identity ? `<div class="field field-always-visible"><div class="label">身份/职业</div><div>${escapeHtml(character.identity)}</div></div>` : ''}
                ${character.personality ? `<div class="field field-always-visible"><div class="label">性格</div><div style="font-size: 12px; line-height: 1.4;">${escapeHtml(character.personality.slice(0, 100))}${character.personality.length > 100 ? '...' : ''}</div></div>` : ''}
                ${character.behavior ? `<div class="field field-always-visible"><div class="label">行为习惯</div><div style="font-size: 12px; line-height: 1.4;">${escapeHtml(character.behavior.slice(0, 100))}${character.behavior.length > 100 ? '...' : ''}</div></div>` : ''}
                ${character.other_info ? `<div class="field field-always-visible"><div class="label">其他信息</div><div style="font-size: 12px; line-height: 1.4;">${escapeHtml(character.other_info.slice(0, 100))}${character.other_info.length > 100 ? '...' : ''}</div></div>` : ''}
                ${characterAudioListHtml()}
                <div class="field field-collapsible">
                  <button class="mini-btn character-download-btn" type="button" data-img-url="${escapeHtml(character.reference_image)}" style="width: 100%;">下载图片</button>
                </div>
                <div class="field field-collapsible btn-row">
                  <button class="mini-btn character-edit-btn" type="button">编辑</button>
                </div>
              `;

              // 重新绑定角色音频区（新增/删除/输出口拖线）
              renderCharacterAudioList(el, node);
              bindCharacterAudioEvents(el, node);

              // 重新绑定按钮事件
              const editBtn = nodeBody.querySelector('.character-edit-btn');

              if (editBtn) {
                editBtn.addEventListener('click', (e) => {
                  e.stopPropagation();
                  openCharacterEditModal(savedNodeId, character);
                });
              }

              // 多服装参考图点击放大
              const multiImgList = nodeBody.querySelectorAll('.character-multi-preview-img');
              multiImgList.forEach(img => {
                img.addEventListener('click', (e) => {
                  e.stopPropagation();
                  const imgUrl = img.dataset.refImg;
                  const imgLabel = img.dataset.refLabel;
                  openImageModal(imgUrl, imgLabel || '服装参考图');
                });
              });
            }
            
            el.querySelector('.node-title').textContent = `角色: ${result.data.name}`;
          }
          
          document.getElementById('editCharacterModal').classList.remove('show');
          currentEditingCharacterNodeId = null;
          safeAutoSave();
        } else {
          showToast(result.message || (typeof window !== 'undefined' && window.t ? window.t("legacy_ec99e5c45d64") : "更新失败"), 'error');
        }
      } catch (error) {
        console.error('更新角色失败:', error);
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_ec99e5c45d64") : "更新失败"), 'error');
      } finally {
        saveBtn.disabled = false;
        saveBtn.textContent = '保存';
      }
    }
    
    document.getElementById('editCharacterModalClose').addEventListener('click', () => {
      document.getElementById('editCharacterModal').classList.remove('show');
      currentEditingCharacterNodeId = null;
    });
    
    document.getElementById('editCharacterCancelBtn').addEventListener('click', () => {
      document.getElementById('editCharacterModal').classList.remove('show');
      currentEditingCharacterNodeId = null;
    });
    
    document.getElementById('editCharacterSaveBtn').addEventListener('click', saveCharacterEdit);
    
    document.getElementById('editCharacterModal').addEventListener('click', (e) => {
      if (e.target.id === 'editCharacterModal') {
        document.getElementById('editCharacterModal').classList.remove('show');
        currentEditingCharacterNodeId = null;
      }
    });

    // 编辑角色多服装参考图添加按钮事件
    document.getElementById('editCharacterMultiImageAddBtn').addEventListener('click', () => {
      const fileInput = document.getElementById('editCharacterMultiImageFile');
      const labelInput = document.getElementById('editCharacterMultiImageLabel');
      const listEl = document.getElementById('editCharacterMultiImageList');

      if (!fileInput.files || !fileInput.files[0]) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_35fc560913c0") : "请选择图片文件"), 'error');
        return;
      }
      const file = fileInput.files[0];
      const maxSize = uploadConfig.max_image_size_mb * 1024 * 1024;
      if (file.size > maxSize) {
        showToast((typeof window !== 'undefined' && window.t ? window.t("legacy_1ecca18fc83f", { value0: maxSize / 1024 / 1024 }) : `图片不能超过${maxSize / 1024 / 1024}MB`), 'error');
        return;
      }

      let label = labelInput.value.trim() || '服装';

      const reader = new FileReader();
      reader.onload = (e) => {
        const imgWrapper = document.createElement('div');
        imgWrapper.dataset.multiImage = '';
        imgWrapper.dataset.label = label;
        imgWrapper._file = file;
        imgWrapper.style.cssText = 'position:relative;width:80px;height:80px;border-radius:8px;overflow:hidden;border:1px solid #d1d5db;';
        // 浏览器 <img> 不解码 TIFF：tif 用占位块，提交时后端归一化为 PNG
        const previewBody = (window.isTiffFile && window.isTiffFile(file))
          ? (window.tiffPlaceholderHtml ? window.tiffPlaceholderHtml(file.name) : '')
          : `<img src="${e.target.result}" style="width:100%;height:100%;object-fit:cover;" />`;
        imgWrapper.innerHTML = `
          ${previewBody}
          <div style="position:absolute;bottom:0;left:0;right:0;background:rgba(0,0,0,0.7);color:white;font-size:10px;padding:2px 6px;text-align:center;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(label)}</div>
          <button type="button" style="position:absolute;top:2px;right:2px;background:rgba(239,68,68,0.8);border:none;border-radius:50%;width:20px;height:20px;cursor:pointer;color:white;font-size:12px;line-height:20px;" title="删除">&times;</button>
        `;
        imgWrapper.querySelector('button').addEventListener('click', () => {
          imgWrapper.remove();
        });
        listEl.appendChild(imgWrapper);
      }
      reader.readAsDataURL(file);
      fileInput.value = '';
      labelInput.value = '';
    });

    // 页面加载时初始化
    (async function init(){
      // 加载版本信息
      if(typeof loadAndDisplayEditionInfo === 'function'){
        await loadAndDisplayEditionInfo();
      }
      
      // 初始化世界选择器（await 等待世界下拉框加载完成，确保后续 loadWorkflow
      // 设置 default_world_id 时下拉选项已就绪）
      await initWorldSelector();
      
      // 初始化视频提示词后缀
      if(typeof initVideoPromptSuffix === 'function'){
        initVideoPromptSuffix();
      }

      // i18n 词典就绪后再恢复画布：节点 DOM 文案（导演台标题/按钮等）与随自动保存
      // 落库的分镜视频提示词都在创建期用 t() 求值，词典未加载时 t() 会回落成裸 key
      //（如 director_stage_title、video_prompt_scene），且提示词落库后刷新也不会自愈。
      if(window.ZJTi18n && typeof window.ZJTi18n.whenReady === 'function'){
        const i18nReady = await window.ZJTi18n.whenReady();
        if(!i18nReady){
          console.warn('[i18n] 词典加载超时，画布将以兜底文案渲染');
        }
      }

      const workflowId = getWorkflowIdFromUrl();
      if(workflowId){
        const loadSuccess = await loadWorkflow(workflowId);
        if(loadSuccess){
          startAutoSave();
          await fetchWorkflowConfig();
          startPolling();
        }
      }
    })();

    // 页面关闭前保存
    window.addEventListener('beforeunload', () => {
      stopAutoSave();
    });

