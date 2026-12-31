// ============================
// script_extract_node.js - 剧本提取节点
// 输入视频（连线视频节点或本地上传）→ 后端异步任务（关键帧 + ASR + 多模态智能体）→ 文字剧本
// 结果可编辑，支持一键写入画布"剧本节点"接入下游拆分链路。
// ============================
(function() {
  'use strict';

  var SCRIPT_EXTRACT_PORTS = [
    { direction: 'input', titleI18nKey: 'script_extract_input_port', acceptType: 'video', connectionType: 'connections' }
  ];

  // 轮询间隔与上限：3s × 400 次 = 20 分钟（与后端 TASK_TTL_SECONDS=1800 对齐）
  var POLL_INTERVAL_MS = 3000;
  var POLL_MAX_ATTEMPTS = 400;

  function tr(key, fallback, params) {
    var v = window.t ? window.t(key, params) : null;
    return (v && v !== key) ? v : fallback;
  }

  function authHeaders() {
    if (typeof getAuthHeaders === 'function') return getAuthHeaders();
    return {
      'Authorization': localStorage.getItem('auth_token') || '',
      'X-User-Id': localStorage.getItem('user_id') || '1'
    };
  }

  function isServerVideoUrl(url) {
    return !!url && String(url).indexOf('/upload/') !== -1;
  }

  function createScriptExtractNode(opts) {
    return createNodeBase({
      type: 'script_extract',
      title: function() { return tr('script_extract_title', '剧本提取'); },
      defaultData: {
        videoUrl: '',
        videoName: '',
        scriptContent: '',
        taskId: '',
        taskStage: '',
        taskDone: false,
        lastError: '',
        meta: null,
        frameHeight: 720,
        maxFrames: 24,
        // 提取模型选择：空值 = 自动（后端按 VL 偏好挑选）；与提示词反推节点同模式
        modelName: '',
        modelId: null,
        vendorId: null
      },
      ports: SCRIPT_EXTRACT_PORTS,
      width: 620,
      height: 360,
      titleIcon: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="vertical-align: middle; margin-right: 4px;"><path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H14l6 6v11.5a2.5 2.5 0 0 1-2.5 2.5h-11A2.5 2.5 0 0 1 4 20.5v-15Z"/><path d="M14 3v6h6"/><path d="M8 13h8M8 16.5h5"/></svg>',
      bodyHtml: function() {
        // 横向两栏：左栏（源视频 + 提取参数），右栏（操作 + 剧本结果），降低纵向高度
        return '<div class="script-extract-body">' +
          '<div class="script-extract-col script-extract-col-left">' +
            '<div class="field">' +
              '<div class="label" data-i18n="script_extract_source_label">' + tr('script_extract_source_label', '源视频') + '</div>' +
              '<div class="muted script-extract-source-hint">' + tr('script_extract_source_hint', '连接视频节点，或点击上传本地视频') + '</div>' +
              '<label class="script-extract-upload">' +
                '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 16V4m0 0 4 4m-4-4-4 4"/><path d="M4 16v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/></svg>' +
                '<span data-i18n="script_extract_upload_local">' + tr('script_extract_upload_local', '上传本地视频') + '</span>' +
                '<input class="script-extract-file" type="file" accept="video/*" />' +
              '</label>' +
              '<div class="video-preview-field" style="display:none;">' +
                '<div class="video-preview"><video class="script-extract-thumb" playsinline muted></video></div>' +
                '<div class="script-extract-video-name-row">' +
                  '<div class="gen-meta script-extract-video-name"></div>' +
                  '<button type="button" class="mini-btn script-extract-remove-video" data-i18n="script_extract_remove_video">' + tr('script_extract_remove_video', '移除') + '</button>' +
                '</div>' +
              '</div>' +
            '</div>' +
            '<div class="field">' +
              '<div class="label" data-i18n="script_extract_model_label">' + tr('script_extract_model_label', '提取模型') + '</div>' +
              '<select class="script-extract-model"></select>' +
            '</div>' +
            '<div class="field">' +
              '<div class="label" data-i18n="script_extract_frame_height_label">' + tr('script_extract_frame_height_label', '帧分辨率') + '</div>' +
              '<select class="script-extract-frame-height">' +
                '<option value="720" data-i18n="script_extract_frame_height_720">' + tr('script_extract_frame_height_720', '720P（清晰，读清字幕）') + '</option>' +
                '<option value="480" data-i18n="script_extract_frame_height_480">' + tr('script_extract_frame_height_480', '480P（均衡）') + '</option>' +
                '<option value="360" data-i18n="script_extract_frame_height_360">' + tr('script_extract_frame_height_360', '360P（省量，帧多）') + '</option>' +
              '</select>' +
              '<div class="label script-extract-max-frames-label" data-i18n="script_extract_max_frames_label">' + tr('script_extract_max_frames_label', '最大帧数') + '</div>' +
              '<input class="script-extract-max-frames" type="number" min="4" max="200" step="1" value="24" />' +
              '<div class="muted" data-i18n="script_extract_max_frames_hint">' + tr('script_extract_max_frames_hint', '4~200，按镜头切换自动取帧，超出均匀抽稀') + '</div>' +
            '</div>' +
          '</div>' +
          '<div class="script-extract-col script-extract-col-right">' +
            '<button type="button" class="script-extract-btn" data-i18n="script_extract_btn">' +
              '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m12 3-1.9 5.8a2 2 0 0 1-1.3 1.3L3 12l5.8 1.9a2 2 0 0 1 1.3 1.3L12 21l1.9-5.8a2 2 0 0 1 1.3-1.3L21 12l-5.8-1.9a2 2 0 0 1-1.3-1.3L12 3Z"/></svg>' +
              '<span data-i18n="script_extract_btn">' + tr('script_extract_btn', '提取剧本') + '</span>' +
            '</button>' +
            '<div class="muted script-extract-status" style="display:none;"></div>' +
            '<div class="field script-extract-result-field">' +
              '<div class="label" data-i18n="script_extract_result_label">' + tr('script_extract_result_label', '剧本（可编辑）') + '</div>' +
              '<textarea class="script-extract-content" maxlength="180000" placeholder="' + tr('script_extract_result_placeholder', '提取的文字剧本将显示在这里') + '"></textarea>' +
              '<div class="gen-meta script-extract-meta"></div>' +
              '<div class="script-extract-actions">' +
                '<button type="button" class="script-extract-copy-btn" data-i18n="script_extract_copy">' +
                  '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/></svg>' +
                  tr('script_extract_copy', '复制') +
                '</button>' +
                '<button type="button" class="script-extract-write-btn" data-i18n="script_extract_write_node">' +
                  '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>' +
                  tr('script_extract_write_node', '写入剧本节点') +
                '</button>' +
              '</div>' +
            '</div>' +
          '</div>' +
        '</div>';
      },
      onCreated: function(node, el) {
        var sourceHint = el.querySelector('.script-extract-source-hint');
        var uploadLabel = el.querySelector('.script-extract-upload');
        var fileEl = el.querySelector('.script-extract-file');
        var previewField = el.querySelector('.video-preview-field');
        var thumbVideo = el.querySelector('.script-extract-thumb');
        var nameEl = el.querySelector('.script-extract-video-name');
        var removeVideoBtn = el.querySelector('.script-extract-remove-video');
        var extractBtn = el.querySelector('.script-extract-btn');
        var statusEl = el.querySelector('.script-extract-status');
        var contentEl = el.querySelector('.script-extract-content');
        var metaEl = el.querySelector('.script-extract-meta');
        var copyBtn = el.querySelector('.script-extract-copy-btn');
        var writeBtn = el.querySelector('.script-extract-write-btn');
        var frameHeightEl = el.querySelector('.script-extract-frame-height');
        var maxFramesEl = el.querySelector('.script-extract-max-frames');
        var modelSelect = el.querySelector('.script-extract-model');
        var pollTimer = null;
        var uploading = false;
        // 模型列表异步加载完成后，再恢复已保存选中项的标记
        var pendingRestoreModel = false;

        // 帧分辨率 / 最大帧数：节点参数（用户可调），随工作流持久化
        if (frameHeightEl) {
          frameHeightEl.addEventListener('change', function() {
            var v = parseInt(frameHeightEl.value, 10);
            node.data.frameHeight = [720, 480, 360].indexOf(v) !== -1 ? v : 720;
            safeAutoSave();
          });
        }
        if (maxFramesEl) {
          maxFramesEl.addEventListener('change', function() {
            var v = parseInt(maxFramesEl.value, 10);
            if (isNaN(v)) v = 24;
            v = Math.max(4, Math.min(200, v));
            maxFramesEl.value = String(v);
            node.data.maxFrames = v;
            safeAutoSave();
          });
        }

        // ===== 提取模型下拉（仅 VL 视觉模型；与提示词反推节点共享列表缓存）=====
        // 优先 model_id+vendor_id 双键精确匹配，其次按名称；已保存模型不在列表时回落自动
        function applyModelSelection() {
          if (!modelSelect) return;
          var savedName = node.data.modelName || '';
          var savedId = node.data.modelId;
          var savedVendorId = node.data.vendorId;
          var matchOpt = null;
          var i, opt, optModelId, optVendorId;
          if (savedId !== null && savedId !== undefined) {
            for (i = 0; i < modelSelect.options.length; i++) {
              opt = modelSelect.options[i];
              optModelId = parseInt(opt.dataset.modelId || '', 10);
              optVendorId = parseInt(opt.dataset.vendorId || '', 10);
              if (isNaN(optModelId) || optModelId !== Number(savedId)) continue;
              if (savedVendorId !== null && savedVendorId !== undefined &&
                  !isNaN(optVendorId) && optVendorId !== Number(savedVendorId)) continue;
              matchOpt = opt;
              break;
            }
          }
          if (!matchOpt && savedName) {
            for (i = 0; i < modelSelect.options.length; i++) {
              opt = modelSelect.options[i];
              if (opt.value && opt.value === savedName) { matchOpt = opt; break; }
            }
          }
          if (matchOpt) {
            modelSelect.value = matchOpt.value;
          } else if (savedName || (savedId !== null && savedId !== undefined)) {
            modelSelect.value = '';
            node.data.modelName = '';
            node.data.modelId = null;
            node.data.vendorId = null;
            safeAutoSave();
          } else {
            modelSelect.value = '';
          }
        }

        function renderModelOptions(models) {
          if (!modelSelect) return;
          modelSelect.innerHTML = '';
          var autoOpt = document.createElement('option');
          autoOpt.value = '';
          autoOpt.textContent = tr('script_extract_model_auto', '自动（后端推荐）');
          modelSelect.appendChild(autoOpt);
          (models || []).forEach(function(m) {
            if (!m || !m.name) return;
            var opt = document.createElement('option');
            opt.value = m.name;
            opt.textContent = m.vendor_name ? (m.vendor_name + ' / ' + m.name) : m.name;
            if (m.model_id !== undefined && m.model_id !== null) opt.dataset.modelId = String(m.model_id);
            if (m.vendor_id !== undefined && m.vendor_id !== null) opt.dataset.vendorId = String(m.vendor_id);
            modelSelect.appendChild(opt);
          });
          if (pendingRestoreModel) {
            pendingRestoreModel = false;
            applyModelSelection();
          }
        }

        function loadVlModelOptions() {
          pendingRestoreModel = true;
          // 已有缓存（提示词反推节点或本节点加载过）：直接渲染
          if (window._promptReverseVlModels && window._promptReverseVlModels.length) {
            renderModelOptions(window._promptReverseVlModels);
            return;
          }
          if (window._promptReverseVlModelsLoading) {
            window._promptReverseVlModelsLoading.then(function() {
              if (window._promptReverseVlModels) renderModelOptions(window._promptReverseVlModels);
            }).catch(function() {});
            return;
          }
          window._promptReverseVlModelsLoading = fetch('/api/models', { headers: authHeaders() })
            .then(function(r) { return r.json(); })
            .then(function(data) {
              var models = (data && data.models) ? data.models.filter(function(m) {
                return m && m.supports_vl;
              }) : [];
              models.sort(function(a, b) {
                var va = (a.vendor_name || '').toLowerCase();
                var vb = (b.vendor_name || '').toLowerCase();
                if (va !== vb) return va < vb ? -1 : 1;
                var na = (a.name || '').toLowerCase();
                var nb = (b.name || '').toLowerCase();
                return na < nb ? -1 : (na > nb ? 1 : 0);
              });
              window._promptReverseVlModels = models;
              renderModelOptions(models);
            })
            .catch(function() {
              window._promptReverseVlModelsLoading = null;
              if (!node.data.lastError) {
                updateStatus(tr('script_extract_model_failed', '模型列表加载失败，已使用自动模式'), '#d97706');
              }
            });
        }

        if (modelSelect) {
          modelSelect.addEventListener('change', function() {
            var opt = modelSelect.options[modelSelect.selectedIndex];
            if (opt && opt.value) {
              node.data.modelName = opt.value;
              var mid = parseInt(opt.dataset.modelId || '', 10);
              var vid = parseInt(opt.dataset.vendorId || '', 10);
              node.data.modelId = isNaN(mid) ? null : mid;
              node.data.vendorId = isNaN(vid) ? null : vid;
            } else {
              node.data.modelName = '';
              node.data.modelId = null;
              node.data.vendorId = null;
            }
            safeAutoSave();
          });
          loadVlModelOptions();
        }

        function updateStatus(text, color) {
          if (!statusEl) return;
          statusEl.style.display = text ? 'block' : 'none';
          statusEl.style.color = color || '';
          statusEl.textContent = text || '';
          // 无颜色的状态即"进行中"（关键帧/音轨/转写/撰写阶段），带呼吸圆点
          statusEl.classList.toggle('is-busy', !!text && !color);
        }

        function setBusy(busy) {
          if (extractBtn) extractBtn.disabled = busy;
          if (fileEl) fileEl.disabled = busy;
        }

        function updateMeta(meta) {
          if (!metaEl) return;
          if (!meta) {
            metaEl.style.display = 'none';
            metaEl.textContent = '';
            return;
          }
          var parts = [];
          if (meta.duration_label) parts.push('时长 ' + meta.duration_label);
          if (meta.frame_count !== undefined) parts.push(meta.frame_count + ' 关键帧');
          if (meta.transcript_available) parts.push(tr('script_extract_meta_transcript', '含语音转写'));
          if (meta.model) parts.push(String(meta.model));
          metaEl.textContent = parts.join(' ｜ ');
          metaEl.style.display = parts.length ? 'block' : 'none';
        }

        function showVideo(url, name) {
          if (!url) return;
          node.data.videoUrl = url;
          if (name) node.data.videoName = name;
          if (thumbVideo) thumbVideo.src = proxyDownloadUrl(url);
          if (previewField) previewField.style.display = '';
          if (nameEl) nameEl.textContent = node.data.videoName || '';
          if (sourceHint) sourceHint.style.display = 'none';
          if (uploadLabel) uploadLabel.style.display = 'none';
        }

        // 移除已引用的视频：清空节点数据并恢复上传/连线入口（连线本身由用户在画布上删除）
        function clearVideo() {
          node.data.videoUrl = '';
          node.data.videoName = '';
          if (thumbVideo) { thumbVideo.removeAttribute('src'); thumbVideo.load(); }
          if (previewField) previewField.style.display = 'none';
          if (nameEl) nameEl.textContent = '';
          if (sourceHint) sourceHint.style.display = '';
          if (uploadLabel) uploadLabel.style.display = '';
          safeAutoSave();
        }
        if (removeVideoBtn) removeVideoBtn.addEventListener('click', clearVideo);

        // 输入端口连线：直接接管连线视频节点的 URL（与提取帧节点同款交互）
        bindInputPortEvents(el, node, {
          cssClass: null,
          acceptType: 'video',
          connectionType: 'connections',
          onConnect: function(fromNode) {
            var url = (fromNode && fromNode.data && fromNode.data.url) || '';
            if (url) showVideo(url, (fromNode.data && fromNode.data.name) || '视频');
            safeAutoSave();
          }
        });

        // 本地上传：立即上传拿永久 URL（刷新/重试后仍可用）
        if (fileEl) {
          fileEl.addEventListener('change', async function() {
            var file = fileEl.files && fileEl.files[0];
            if (!file || uploading) return;
            uploading = true;
            setBusy(true);
            updateStatus(tr('script_extract_uploading', '视频上传中...'));
            try {
              var url = typeof uploadFile === 'function' ? await uploadFile(file) : null;
              if (url) {
                showVideo(url, file.name);
                node.data.lastError = '';
                updateStatus('');
              } else {
                updateStatus(tr('script_extract_upload_failed', '视频上传失败'), '#dc2626');
              }
            } catch (e) {
              updateStatus(tr('script_extract_upload_failed', '视频上传失败'), '#dc2626');
            } finally {
              uploading = false;
              setBusy(false);
              safeAutoSave();
            }
          });
        }

        // textarea 手工编辑同步（防抖保存由 safeAutoSave 自带）
        if (contentEl) {
          contentEl.addEventListener('input', function() {
            node.data.scriptContent = contentEl.value;
            safeAutoSave();
          });
        }

        function stopPolling() {
          if (pollTimer) {
            clearInterval(pollTimer);
            pollTimer = null;
          }
        }

        function stageText(stage, progress) {
          if (stage === 'frames') return tr('script_extract_stage_frames', '正在提取关键帧...');
          if (stage === 'audio') return tr('script_extract_stage_audio', '正在提取音轨...');
          if (stage === 'asr') {
            var done = progress && progress.asr_done !== undefined ? progress.asr_done : 0;
            var total = progress && progress.asr_total !== undefined ? progress.asr_total : 0;
            if (total > 0) {
              return tr('script_extract_stage_asr', '正在转写语音 ({done}/{total})...', { done: done, total: total });
            }
            return tr('script_extract_extracting', '提取中...');
          }
          if (stage === 'llm') return tr('script_extract_stage_llm', '智能体正在撰写剧本...');
          return tr('script_extract_extracting', '提取中...');
        }

        function finishSuccess(result) {
          stopPolling();
          node.data.taskDone = true;
          node.data.taskStage = 'done';
          node.data.lastError = '';
          if (result && result.script) node.data.scriptContent = result.script;
          node.data.meta = (result && result.meta) || null;
          if (contentEl) contentEl.value = node.data.scriptContent;
          updateMeta(node.data.meta);
          updateStatus('');
          setBusy(false);
          safeAutoSave();
        }

        function finishFailed(error) {
          stopPolling();
          node.data.taskDone = true;
          node.data.taskStage = 'done';
          node.data.lastError = error || tr('script_extract_failed', '提取失败');
          updateStatus(tr('script_extract_failed', '提取失败') + '：' + node.data.lastError, '#dc2626');
          setBusy(false);
          safeAutoSave();
        }

        function pollStatus(taskId) {
          stopPolling();
          var attempts = 0;
          pollTimer = setInterval(async function() {
            attempts++;
            if (attempts > POLL_MAX_ATTEMPTS) {
              finishFailed(tr('script_extract_timeout', '提取超时，请重试'));
              return;
            }
            try {
              var resp = await fetch('/api/video-workflow/extract-script/status/' + encodeURIComponent(taskId), {
                method: 'GET',
                headers: authHeaders()
              });
              if (resp.status === 404) {
                node.data.taskId = '';
                finishFailed(tr('script_extract_task_lost', '任务已失效，请重新提取'));
                return;
              }
              var result = await resp.json();
              if (!result || result.code !== 0 || !result.data) return; // 偶发错误：继续轮询
              var data = result.data;
              node.data.taskStage = data.stage || '';
              if (data.status === 'success') {
                finishSuccess(data.result);
              } else if (data.status === 'failed') {
                finishFailed(data.error || '');
              } else {
                updateStatus(stageText(data.stage, data.progress));
              }
            } catch (e) {
              // 网络抖动：继续轮询
            }
          }, POLL_INTERVAL_MS);
        }

        async function startExtract() {
          var url = node.data.videoUrl;
          if (!isServerVideoUrl(url)) {
            showToast(tr('script_extract_no_video', (typeof window !== 'undefined' && window.t ? window.t("legacy_c77c851bd210") : "请先上传视频或连接视频节点")), 'error');
            return;
          }
          setBusy(true);
          node.data.lastError = '';
          node.data.taskDone = false;
          node.data.scriptContent = '';
          node.data.meta = null;
          if (contentEl) contentEl.value = '';
          updateMeta(null);
          updateStatus(tr('script_extract_extracting', '提取中...'));
          try {
            var resp = await fetch('/api/video-workflow/extract-script', {
              method: 'POST',
              headers: Object.assign({ 'Content-Type': 'application/json' }, authHeaders()),
              body: JSON.stringify({
                video_url: url,
                max_frames: node.data.maxFrames || 24,
                frame_height: node.data.frameHeight || 720,
                model: node.data.modelName || null,
                model_id: node.data.modelId,
                vendor_id: node.data.vendorId
              })
            });
            var result = await resp.json();
            if (resp.status === 409 || (result && result.code === -1 && /已有剧本提取任务/.test(result.message || ''))) {
              updateStatus(result.message || tr('script_extract_conflict', '已有提取任务进行中'), '#d97706');
              setBusy(false);
              return;
            }
            if (result && result.code === 0 && result.data && result.data.task_id) {
              node.data.taskId = result.data.task_id;
              safeAutoSave();
              pollStatus(node.data.taskId);
            } else {
              finishFailed((result && result.message) || ('HTTP ' + resp.status));
            }
          } catch (e) {
            finishFailed(e && e.message ? e.message : 'network error');
          }
        }

        if (extractBtn) extractBtn.addEventListener('click', startExtract);

        // 复制到剪贴板
        if (copyBtn) copyBtn.addEventListener('click', async function() {
          var text = node.data.scriptContent || (contentEl && contentEl.value) || '';
          if (!text) return;
          try {
            if (navigator.clipboard && navigator.clipboard.writeText) {
              await navigator.clipboard.writeText(text);
            } else {
              contentEl.select();
              document.execCommand('copy');
            }
            showToast(tr('script_extract_copied', (typeof window !== 'undefined' && window.t ? window.t("legacy_8f6f8d979c98") : "已复制")), 'success');
          } catch (e) {
            showToast(tr('script_extract_copy_failed', (typeof window !== 'undefined' && window.t ? window.t("legacy_753d8bb0da99") : "复制失败")), 'error');
          }
        });

        // 写入画布"剧本节点"（script_node），复用下游拆分链路
        if (writeBtn) writeBtn.addEventListener('click', function() {
          var text = (contentEl && contentEl.value) || node.data.scriptContent || '';
          if (!text) {
            showToast(tr('script_extract_no_content', (typeof window !== 'undefined' && window.t ? window.t("legacy_177894f42041") : "没有可写入的剧本内容")), 'error');
            return;
          }
          if (typeof createScriptNode !== 'function') {
            showToast(tr('script_extract_write_failed', (typeof window !== 'undefined' && window.t ? window.t("legacy_2ba115ec9022") : "写入剧本节点失败")), 'error');
            return;
          }
          var scriptNodeId = createScriptNode();
          var scriptNode = state.nodes.find(function(n) { return n.id === scriptNodeId; });
          if (!scriptNode) return;
          scriptNode.data.scriptContent = text;
          var scriptEl = document.querySelector('.node[data-node-id="' + scriptNodeId + '"]');
          var textarea = scriptEl && scriptEl.querySelector('.script-textarea');
          if (textarea) {
            textarea.value = text;
            textarea.dispatchEvent(new Event('input', { bubbles: true }));
          }
          safeAutoSave();
          showToast(tr('script_extract_written', (typeof window !== 'undefined' && window.t ? window.t("legacy_41872e6ffd7a") : "已写入剧本节点")), 'success');
        });

        // 恢复入口：restoreDomFn 在数据合并后调用（onCreated 时 data 还是默认值，
        // 基于恢复数据的回填必须放在这里——时序见 node_base.createNodeWithDataFactory）
        el._restoreScriptExtractState = function() {
          if (node.data.videoUrl) showVideo(node.data.videoUrl, node.data.videoName);
          if (frameHeightEl) {
            frameHeightEl.value = String(node.data.frameHeight || 720);
            if (!frameHeightEl.value) frameHeightEl.value = '720';
          }
          if (maxFramesEl) maxFramesEl.value = String(node.data.maxFrames || 24);
          // 已保存的提取模型：列表已加载则立即回填；未加载完成时由 loadVlModelOptions
          // 的 pendingRestoreModel 标记在渲染后补选（onCreated 已调用 loadVlModelOptions）
          if (modelSelect && (node.data.modelName || node.data.modelId !== null) &&
              window._promptReverseVlModels) {
            applyModelSelection();
          }
          if (contentEl) contentEl.value = node.data.scriptContent || '';
          updateMeta(node.data.meta);
          // 上次任务未完成（刷新后回来）→ 接续轮询
          if (node.data.taskId && !node.data.taskDone && !node.data.scriptContent) {
            setBusy(true);
            updateStatus(tr('script_extract_extracting', '提取中...'));
            pollStatus(node.data.taskId);
          } else if (node.data.lastError) {
            updateStatus(tr('script_extract_failed', '提取失败') + '：' + node.data.lastError, '#dc2626');
          }
        };
      }
    });
  }

  // 恢复工厂：全部回填逻辑在 el._restoreScriptExtractState（onCreated 闭包内，
  // 可访问 applyModelSelection/updateMeta/pollStatus 等内部函数）
  var createScriptExtractNodeWithData = createNodeWithDataFactory(
    createScriptExtractNode,
    function(el) {
      if (typeof el._restoreScriptExtractState === 'function') el._restoreScriptExtractState();
    }
  );

  // 注册到全局
  window.createScriptExtractNode = createScriptExtractNode;
  window.createScriptExtractNodeWithData = createScriptExtractNodeWithData;

  // 注册到节点注册表
  registerNodeType('script_extract', {
    createFn: createScriptExtractNode,
    createWithDataFn: createScriptExtractNodeWithData
  });

})();
