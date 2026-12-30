// ============================
// video_enhance_node.js - 视频高清修复节点
// 输入：视频节点（state.connections）
// 提交：POST /api/video-enhance（video_url + 时长回退档 + params）
// 输出：新建视频节点并轮询 /api/get-status/{project_id}，成功后回填成片
// ============================

(function () {
  var MIN_DURATION = 4;
  var MAX_DURATION = 15;
  var TASK_KEY = 'video_enhance';
  var DURATIONS = [];
  for (var s = MIN_DURATION; s <= MAX_DURATION; s++) DURATIONS.push(s);

  // TaskConfig 未加载时的兜底算力（与 docs/backend/video_enhance_runninghub_v2.md 一致）
  var FALLBACK_POWER = {
    4: 10, 5: 12, 6: 16, 7: 18, 8: 20, 9: 22,
    10: 26, 11: 28, 12: 32, 13: 34, 14: 36, 15: 40
  };

  var PORTS = [
    { direction: 'input', title: textOf('video_enhance_input_port', '输入视频'), acceptType: 'video', connectionType: 'connections' },
    { direction: 'output', title: textOf('video_enhance_output_port', '输出到视频节点') }
  ];

  // projectId -> true，防止提交后与重载恢复同时启动多个轮询
  var activePolls = {};

  function textOf(key, fallback, params) {
    if (typeof window !== 'undefined' && typeof window.t === 'function') {
      var translated = window.t(key, params || {});
      if (translated && translated !== key) return translated;
    }
    if (!fallback) return key;
    if (!params) return fallback;
    return fallback.replace(/\{(\w+)\}/g, function (_m, name) {
      return params[name] !== undefined ? params[name] : _m;
    });
  }

  // 与后端 _snap_duration_to_enhance_tier 同口径：向上取整、下限 4、上限 15。
  function resolveEnhanceDuration(sourceSeconds) {
    var num = Number(sourceSeconds);
    var known = sourceSeconds != null && sourceSeconds !== '' && isFinite(num) && num > 0;
    var tier = known ? Math.max(MIN_DURATION, Math.ceil(num)) : null;
    return {
      known: known,
      tier: tier,
      outOfRange: tier != null && tier > MAX_DURATION
    };
  }

  function isUsableVideoUrl(url) {
    if (!url || typeof url !== 'string') return false;
    if (url.indexOf('blob:') === 0 || url.indexOf('data:') === 0) return false;
    return url.charAt(0) === '/' || url.indexOf('http://') === 0 || url.indexOf('https://') === 0;
  }

  function readErrorDetail(result) {
    if (!result) return '';
    if (typeof result.detail === 'string') return result.detail;
    if (Array.isArray(result.detail)) {
      return result.detail.map(function (item) {
        if (!item) return '';
        if (typeof item === 'string') return item;
        return item.msg || item.message || '';
      }).filter(Boolean).join('；');
    }
    if (typeof result.message === 'string') return result.message;
    if (typeof result.error === 'string') return result.error;
    return '';
  }

  // 解析源视频连接：优先视频→修复节点的入线；兼容修复节点→已有视频的反向连线，
  // 但排除已经生成的结果节点，避免二次提交时把结果片当成源片。
  function findVideoSourceConnection(nodeId, resultNodeId, connections, nodes) {
    connections = connections || [];
    nodes = nodes || [];
    var incoming = connections.find(function (c) {
      if (String(c.to) !== String(nodeId)) return false;
      return nodes.some(function (n) { return n.id === c.from && n.type === 'video'; });
    });
    if (incoming) {
      return {
        node: nodes.find(function (n) { return n.id === incoming.from && n.type === 'video'; }),
        connection: incoming,
        direction: 'incoming'
      };
    }

    var outgoing = connections.find(function (c) {
      if (String(c.from) !== String(nodeId)) return false;
      if (resultNodeId != null && String(c.to) === String(resultNodeId)) return false;
      return nodes.some(function (n) { return n.id === c.to && n.type === 'video'; });
    });
    if (outgoing) {
      return {
        node: nodes.find(function (n) { return n.id === outgoing.to && n.type === 'video'; }),
        connection: outgoing,
        direction: 'outgoing'
      };
    }
    return null;
  }

  function createVideoEnhanceNode(opts) {
    return createNodeBase({
      type: 'video_enhance',
      cssClass: 'video-enhance-node',
      title: function () { return textOf('video_enhance_title', '视频高清修复'); },
      defaultData: {
        videoUrl: '',
        videoName: '',
        sourceNodeId: null,
        sourceDuration: null,
        durationOutOfRange: false,
        durationUserSet: false,
        duration: 5,
        params: {},
        status: 'idle',
        statusMessage: '',
        lastProjectId: null,
        resultNodeId: null
      },
      ports: PORTS,
      width: 300,
      height: 360,
      titleIcon: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="vertical-align: middle; margin-right: 4px;"><path d="M4 8h16v12H4z"/><path d="M8 4h8M12 4v4"/><path d="M9 14l2 2 4-4"/></svg>',
      bodyHtml: function () {
        var options = DURATIONS.map(function (sec) {
          return '<option value="' + sec + '">' + sec + '</option>';
        }).join('');
        return '<div class="field field-always-visible video-preview-field" style="display:none;">' +
            '<div class="label">' + textOf('video_enhance_preview', '原视频') + '</div>' +
            '<div class="video-preview"><video class="video-thumb" playsinline muted></video></div>' +
            '<div class="gen-meta video-name"></div>' +
          '</div>' +
          '<div class="field field-always-visible">' +
            '<div class="label">' + textOf('video_enhance_duration', '时长档位（秒）') + '</div>' +
            '<select class="source-select enhance-duration">' + options + '</select>' +
            '<div class="gen-meta duration-hint"></div>' +
          '</div>' +
          '<div class="field field-always-visible enhance-params-field" style="display:none;">' +
            '<div class="label">' + textOf('video_enhance_params', '修复参数') + '</div>' +
            '<div class="enhance-params"></div>' +
          '</div>' +
          '<div class="field field-always-visible">' +
            '<div class="label">' + textOf('video_enhance_power_label', '算力') + '</div>' +
            '<div class="gen-meta computing-power-value"></div>' +
          '</div>' +
          '<div class="field field-always-visible">' +
            '<button class="gen-btn enhance-submit-btn" type="button">' + textOf('video_enhance_btn', '开始高清修复') + '</button>' +
          '</div>' +
          '<div class="field field-always-visible status-field" style="display:none;">' +
            '<div class="gen-meta status"></div>' +
          '</div>';
      },
      onCreated: function (node, el) {
        var previewField = el.querySelector('.video-preview-field');
        var thumbVideo = el.querySelector('.video-thumb');
        var nameEl = el.querySelector('.video-name');
        var durationSelect = el.querySelector('.enhance-duration');
        var hintEl = el.querySelector('.duration-hint');
        var powerEl = el.querySelector('.computing-power-value');
        var paramsField = el.querySelector('.enhance-params-field');
        var paramsEl = el.querySelector('.enhance-params');
        var submitBtn = el.querySelector('.enhance-submit-btn');
        var statusField = el.querySelector('.status-field');
        var statusEl = el.querySelector('.status');
        var paramsSchema = [];

        function showStatus(message, color) {
          if (!message) {
            statusField.style.display = 'none';
            statusEl.textContent = '';
            return;
          }
          statusField.style.display = '';
          setStatusEl(statusEl, message, color || '');
        }

        function currentTier() {
          var value = Number(durationSelect.value);
          return DURATIONS.indexOf(value) !== -1 ? value : Number(node.data.duration) || MIN_DURATION;
        }

        function refreshPower() {
          if (node.data.durationOutOfRange) {
            powerEl.textContent = textOf('video_enhance_duration_range', '仅支持 4–15 秒');
            return;
          }
          var tier = currentTier();
          var power = 0;
          try {
            if (window.TaskConfig && typeof window.TaskConfig.getComputingPower === 'function') {
              power = Number(window.TaskConfig.getComputingPower(TASK_KEY, tier)) || 0;
            }
          } catch (error) {
            power = 0;
          }
          if (!power) power = FALLBACK_POWER[tier] || 0;
          powerEl.textContent = textOf('video_enhance_power', '预计消耗 {power} 算力', { power: power });
        }

        function refreshHint() {
          hintEl.classList.toggle('is-error', !!node.data.durationOutOfRange);
          if (node.data.durationOutOfRange) {
            hintEl.textContent = textOf('video_enhance_duration_too_long', '视频超过 15 秒上限，请先截取后再修复');
            return;
          }
          if (node.data.sourceDuration != null) {
            hintEl.textContent = textOf('video_enhance_duration_detected', '按探测时长吸附为 {seconds} 秒档；服务端会以实际探测为准', {
              seconds: node.data.sourceDuration
            });
            return;
          }
          hintEl.textContent = textOf('video_enhance_duration_unknown', '未能读取时长；该档位仅在服务端探测失败时作为回退');
        }

        function refreshSubmitEnabled() {
          var busy = node.data.status === 'submitting';
          submitBtn.disabled = busy || !!node.data.durationOutOfRange;
          if (!busy) submitBtn.textContent = textOf('video_enhance_btn', '开始高清修复');
        }

        function refreshAll() {
          refreshPower();
          refreshHint();
          refreshSubmitEnabled();
        }

        node.refreshEnhance = refreshAll;

        node.showVideoPreview = function (url, name) {
          node.data.videoUrl = url || '';
          node.data.videoName = name || '';
          if (!url) {
            previewField.style.display = 'none';
            nameEl.textContent = '';
            try { thumbVideo.removeAttribute('src'); thumbVideo.load(); } catch (error) {}
            return;
          }
          setupVideoThumbnail(thumbVideo, url);
          thumbVideo.addEventListener('loadedmetadata', function onMeta() {
            var resolved = resolveEnhanceDuration(thumbVideo.duration);
            if (resolved.known) node.applyDetectedDuration(thumbVideo.duration);
          }, { once: true });
          try { thumbVideo.load(); } catch (error) {}
          previewField.style.display = '';
          nameEl.textContent = name || '';
        };

        node.applyDetectedDuration = function (sourceSeconds) {
          var resolved = resolveEnhanceDuration(sourceSeconds);
          node.data.sourceDuration = resolved.tier;
          node.data.durationOutOfRange = resolved.outOfRange;
          if (resolved.tier != null && !node.data.durationUserSet && DURATIONS.indexOf(resolved.tier) !== -1) {
            node.data.duration = resolved.tier;
            durationSelect.value = String(resolved.tier);
          }
          refreshAll();
        };

        node.applyVideoSource = function (fromNode) {
          node.data.durationUserSet = false;
          node.data.sourceNodeId = fromNode ? fromNode.id : null;
          var url = (fromNode && fromNode.data && fromNode.data.url) || '';
          var name = (fromNode && fromNode.data && fromNode.data.name) || '';
          node.showVideoPreview(url, name);
          var known = fromNode && fromNode.data ? fromNode.data.duration : null;
          if (known != null && known !== '' && isFinite(Number(known)) && Number(known) > 0) {
            node.applyDetectedDuration(known);
          } else if (!url) {
            node.applyDetectedDuration(null);
          } else {
            node.data.sourceDuration = null;
            node.data.durationOutOfRange = false;
            refreshAll();
          }
        };

        node.clearVideoInput = function (opts) {
          node.data.videoUrl = '';
          node.data.videoName = '';
          node.data.sourceNodeId = null;
          node.data.sourceDuration = null;
          node.data.durationOutOfRange = false;
          node.data.durationUserSet = false;
          node.showVideoPreview('', '');
          refreshAll();
          if (!opts || !opts.skipSave) safeAutoSave();
        };

        function findConnectedVideo() {
          return findVideoSourceConnection(node.id, node.data.resultNodeId, state.connections, state.nodes);
        }

        bindInputPortEvents(el, node, {
          acceptType: 'video',
          connectionType: 'connections',
          single: true,
          occupiedToastKey: 'video_enhance_one_video',
          onConnect: function (fromNode) {
            node.applyVideoSource(fromNode);
          }
        });

        durationSelect.addEventListener('change', function () {
          var tier = Number(durationSelect.value);
          if (DURATIONS.indexOf(tier) === -1) return;
          node.data.duration = tier;
          node.data.durationUserSet = true;
          refreshPower();
          safeAutoSave();
        });

        function readParams() {
          var values = {};
          paramsEl.querySelectorAll('[data-param-key]').forEach(function (select) {
            values[select.dataset.paramKey] = select.value;
          });
          return values;
        }

        function renderParamsSchema() {
          if (!paramsSchema.length) {
            paramsField.style.display = 'none';
            return;
          }
          paramsField.style.display = '';
          paramsEl.innerHTML = paramsSchema.map(function (param) {
            var options = (param.options || []).map(function (opt) {
              return '<option value="' + escapeHtml(String(opt.value)) + '">' + escapeHtml(String(opt.label || opt.value)) + '</option>';
            }).join('');
            return '<div class="field">' +
              '<label class="label">' + escapeHtml(String(param.label || param.key)) + '</label>' +
              '<select class="source-select" data-param-key="' + escapeHtml(String(param.key)) + '">' + options + '</select>' +
            '</div>';
          }).join('');

          paramsSchema.forEach(function (param) {
            var select = paramsEl.querySelector('[data-param-key="' + param.key + '"]');
            if (!select) return;
            var saved = node.data.params && node.data.params[param.key];
            select.value = saved != null ? String(saved) : String(param.default);
            select.addEventListener('change', function () {
              if (!node.data.params || typeof node.data.params !== 'object') node.data.params = {};
              node.data.params[param.key] = select.value;
              safeAutoSave();
            });
          });
        }

        async function loadParamsSchema() {
          if (!window.TaskConfig || typeof window.TaskConfig.load !== 'function') return;
          try {
            await window.TaskConfig.load();
            var task = window.TaskConfig.getTaskByKey(TASK_KEY);
            paramsSchema = task && Array.isArray(task.params_schema)
              ? task.params_schema.filter(function (p) { return p && p.key && p.type === 'select'; })
              : [];
            renderParamsSchema();
          } catch (error) {
            console.error('加载视频高清修复参数失败:', error);
            paramsSchema = [];
            paramsField.style.display = 'none';
          }
        }

        function createResultVideoNode(projectId) {
          var sourceEl = canvasEl.querySelector('.node[data-node-id="' + node.id + '"]');
          var offsetX = (sourceEl ? sourceEl.offsetWidth : 300) + 60;
          var newVideoId = createVideoNode({ x: node.x + offsetX, y: node.y, checkCollision: true });
          state.connections.push({
            id: state.nextConnId++,
            from: node.id,
            to: newVideoId
          });
          var videoNode = state.nodes.find(function (n) { return n.id === newVideoId; });
          if (videoNode) {
            videoNode.data.project_id = projectId;
            if (window.AiToolTimeline) window.AiToolTimeline.markNodeGenerating(newVideoId);
          }
          var videoEl = canvasEl.querySelector('.node[data-node-id="' + newVideoId + '"]');
          if (videoEl) {
            var statusField = videoEl.querySelector('.video-status-field');
            var statusEl = videoEl.querySelector('.video-status');
            if (statusField && statusEl) {
              statusField.style.display = 'block';
              setStatusEl(statusEl, textOf('video_enhance_result_generating', '修复中...'));
            }
          }
          renderAllConnections();
          renderMinimap();
          safeAutoSave();
          return newVideoId;
        }

        function applyTaskResult(videoNodeId, task) {
          var videoNode = state.nodes.find(function (n) { return n.id === videoNodeId; });
          var videoEl = canvasEl.querySelector('.node[data-node-id="' + videoNodeId + '"]');
          if (!videoNode || !videoEl) return;

          var statusField = videoEl.querySelector('.video-status-field');
          var statusEl = videoEl.querySelector('.video-status');
          if (task && task.status === 'SUCCESS' && task.result) {
            var videoUrl = normalizeVideoUrl(task.result);
            if (videoUrl) {
              videoNode.data.url = videoUrl;
              videoNode.data.name = 'enhanced.mp4';
              videoNode.data.lastError = '';
              setupVideoThumbnail(videoEl.querySelector('.video-thumb'), videoUrl);
              var nameEl2 = videoEl.querySelector('.video-name');
              if (nameEl2) nameEl2.textContent = textOf('video_enhance_result_name', '高清修复视频');
              var previewField2 = videoEl.querySelector('.video-preview-field');
              if (previewField2) previewField2.style.display = 'block';
              var actionsField = videoEl.querySelector('.video-preview-actions-field');
              if (actionsField) actionsField.style.display = 'block';
              if (statusField && statusEl) setStatusEl(statusEl, '✓ ' + textOf('video_enhance_result_success', '修复完成'), '#16a34a');
              showToast(textOf('video_enhance_result_done', (typeof window !== 'undefined' && window.t ? window.t("legacy_9a5226ff14e0") : "高清修复完成")), 'success');
            } else if (statusField && statusEl) {
              setStatusEl(statusEl, '✗ ' + textOf('video_enhance_result_missing_url', '任务成功但未返回视频地址'), '#dc2626');
            }
          } else if (task && (task.status === 'FAILED' || task.status === 'CANCELLED')) {
            var reason = task.error || textOf('video_enhance_result_failed', '修复任务失败');
            videoNode.data.lastError = reason;
            if (statusField && statusEl) setStatusEl(statusEl, '✗ ' + reason, '#dc2626');
          }
          renderAllConnections();
          renderMinimap();
          safeAutoSave();
        }

        function startResultPolling(projectId, videoNodeId) {
          var key = String(projectId);
          if (activePolls[key] || typeof pollVideoStatus !== 'function') return;
          activePolls[key] = true;
          pollVideoStatus(
            [projectId],
            function () {},
            function (statusResult) {
              activePolls[key] = false;
              var task = statusResult && statusResult.tasks ? statusResult.tasks[0] : null;
              applyTaskResult(videoNodeId, task);
            },
            function (error) {
              activePolls[key] = false;
              var videoEl = canvasEl.querySelector('.node[data-node-id="' + videoNodeId + '"]');
              var statusEl = videoEl && videoEl.querySelector('.video-status');
              if (statusEl) setStatusEl(statusEl, textOf('video_enhance_poll_timeout', '状态查询超时，可点击「状态」查看任务时间轴'), '#f59e0b');
              console.warn('[视频高清修复] 轮询结束:', error);
            }
          );
        }

        // 供工作流恢复钩子在节点数据合并后继续轮询未完成任务
        node.startResultPolling = startResultPolling;

        async function submitEnhance() {
          if (node.data.status === 'submitting') return;
          var sourceInfo = findConnectedVideo();
          var source = sourceInfo && sourceInfo.node;
          if (!source) {
            showToast(textOf('video_enhance_no_video', (typeof window !== 'undefined' && window.t ? window.t("legacy_02346f0b04d2") : "请先连接视频节点")), 'error');
            return;
          }
          var url = source.data && source.data.url || '';
          if (source.data && source.data.project_id && !url) {
            showToast(textOf('video_enhance_generating', (typeof window !== 'undefined' && window.t ? window.t("legacy_fa97214196fb") : "视频还在生成，请等成片后再修复")), 'warning');
            return;
          }
          if (typeof url === 'string' && url.indexOf('blob:') === 0) {
            showToast(textOf('video_enhance_uploading', (typeof window !== 'undefined' && window.t ? window.t("legacy_4a2f4c211896") : "视频还在上传，请稍候")), 'warning');
            return;
          }
          if (!isUsableVideoUrl(url)) {
            showToast(textOf('video_enhance_bad_url', (typeof window !== 'undefined' && window.t ? window.t("legacy_43f63b1a7163") : "请使用已上传到服务器的视频")), 'error');
            return;
          }
          if (node.data.durationOutOfRange) {
            showToast(textOf('video_enhance_duration_too_long', (typeof window !== 'undefined' && window.t ? window.t("legacy_cf8200c25d79") : "视频超过 15 秒上限，请先截取后再修复")), 'error');
            return;
          }

          // 反向连线在提交时自动纠正为「视频输出 → 修复节点输入」，后续保存/重载方向一致
          if (sourceInfo.direction === 'outgoing') {
            state.connections = state.connections.filter(function (c) { return c.id !== sourceInfo.connection.id; });
            state.connections.push({
              id: state.nextConnId++,
              from: source.id,
              to: node.id
            });
            node.applyVideoSource(source);
            renderAllConnections();
            if (node.data.durationOutOfRange) {
              showToast(textOf('video_enhance_duration_too_long', (typeof window !== 'undefined' && window.t ? window.t("legacy_cf8200c25d79") : "视频超过 15 秒上限，请先截取后再修复")), 'error');
              return;
            }
          }

          var duration = currentTier();
          node.data.videoUrl = url;
          node.data.videoName = source.data.name || node.data.videoName || '';
          node.data.duration = duration;
          node.data.status = 'submitting';
          node.data.statusMessage = '';
          setBtnLoading(submitBtn, textOf('video_enhance_submitting', '提交中...'));
          showStatus(textOf('video_enhance_submitting', '提交中...'), '');

          try {
            var formData = new FormData();
            formData.append('video_url', url);
            formData.append('duration_seconds', String(duration));
            if (paramsSchema.length) formData.append('params', JSON.stringify(readParams()));
            if (typeof appendAuthToForm === 'function') appendAuthToForm(formData);

            var token = typeof getAuthToken === 'function' ? getAuthToken() : '';
            var response = await fetch('/api/video-enhance', {
              method: 'POST',
              headers: token ? { 'Authorization': 'Bearer ' + token } : {},
              body: formData
            });
            var result = null;
            try { result = await response.json(); } catch (parseError) { result = null; }

            if (!response.ok || !result || result.success !== true || !result.project_id) {
              var message = readErrorDetail(result) || textOf('video_enhance_failed', '高清修复提交失败');
              if (response.status === 401) message = textOf('video_enhance_login', '请先登录');
              node.data.status = 'error';
              node.data.statusMessage = message;
              showStatus(message, '#ef4444');
              showToast(message, 'error');
              return;
            }

            node.data.status = 'submitted';
            node.data.statusMessage = '';
            node.data.lastProjectId = result.project_id;
            showStatus(textOf('video_enhance_submitted', '已提交，修复结果将出现在新的视频节点'), '#22c55e');
            var newVideoId = createResultVideoNode(result.project_id);
            node.data.resultNodeId = newVideoId;
            safeAutoSave();
            startResultPolling(result.project_id, newVideoId);
            showToast(textOf('video_enhance_success', (typeof window !== 'undefined' && window.t ? window.t("legacy_b64f30137653") : "已提交高清修复")), 'success');
          } catch (error) {
            console.error('视频高清修复提交失败:', error);
            node.data.status = 'error';
            node.data.statusMessage = textOf('video_enhance_network', '网络错误，请稍后重试');
            showStatus(node.data.statusMessage, '#ef4444');
            showToast(node.data.statusMessage, 'error');
          } finally {
            if (node.data.status === 'submitting') node.data.status = 'idle';
            refreshSubmitEnabled();
          }
        }

        submitBtn.addEventListener('click', function (event) {
          event.stopPropagation();
          submitEnhance();
        });

        durationSelect.value = String(node.data.duration || MIN_DURATION);
        refreshAll();
        loadParamsSchema();
      }
    }, opts);
  }

  function restoreVideoEnhanceDom(el, node) {
    var durationSelect = el.querySelector('.enhance-duration');
    if (typeof node.applyDetectedDuration === 'function' && node.data.sourceDuration != null) {
      node.applyDetectedDuration(node.data.sourceDuration);
    }
    var savedDuration = Number(node.data.duration);
    if (!node.data.durationOutOfRange && DURATIONS.indexOf(savedDuration) !== -1 && durationSelect) {
      node.data.duration = savedDuration;
      durationSelect.value = String(savedDuration);
    }
    if (typeof node.refreshEnhance === 'function') node.refreshEnhance();
    if (node.data.videoUrl && typeof node.showVideoPreview === 'function') {
      node.showVideoPreview(node.data.videoUrl, node.data.videoName || '');
    }

    var statusField = el.querySelector('.status-field');
    var statusEl = el.querySelector('.status');
    if (node.data.status === 'submitting') {
      node.data.status = 'idle';
      node.data.statusMessage = '';
      if (statusField && statusEl) {
        statusField.style.display = '';
        setStatusEl(statusEl, textOf('video_enhance_interrupted', '上次提交已中断，无法找回任务，请重新提交'), '#f59e0b');
      }
      if (typeof node.refreshEnhance === 'function') node.refreshEnhance();
    } else if (node.data.status === 'error' && node.data.statusMessage && statusField && statusEl) {
      statusField.style.display = '';
      setStatusEl(statusEl, node.data.statusMessage, '#ef4444');
    } else if (node.data.status === 'submitted' && statusField && statusEl) {
      statusField.style.display = '';
      setStatusEl(statusEl, textOf('video_enhance_submitted', '已提交，修复结果将出现在新的视频节点'), '#22c55e');
      if (node.data.lastProjectId && node.data.resultNodeId) {
        setTimeout(function () {
          var resultNode = state.nodes.find(function (n) { return n.id === node.data.resultNodeId; });
          if (resultNode && resultNode.data && resultNode.data.url) return;
          if (typeof node.startResultPolling === 'function') {
            node.startResultPolling(node.data.lastProjectId, node.data.resultNodeId);
          }
        }, 0);
      }
    }
  }

  var createVideoEnhanceNodeWithData = typeof createNodeWithDataFactory === 'function'
    ? createNodeWithDataFactory(createVideoEnhanceNode, restoreVideoEnhanceDom)
    : null;

  if (typeof registerInputPorts === 'function') {
    registerInputPorts('video_enhance', [{
      selector: '.port.input',
      portType: 'video-in',
      accepts: ['video'],
      connectionType: 'connections',
      guard: function (targetNode) {
        return !state.connections.some(function (c) { return c.to === targetNode.id; });
      },
      onConnect: function (fromNode, targetNode) {
        if (targetNode && typeof targetNode.applyVideoSource === 'function') {
          targetNode.applyVideoSource(fromNode);
        }
      }
    }]);
  }

  if (typeof window !== 'undefined') {
    window.createVideoEnhanceNode = createVideoEnhanceNode;
    window.createVideoEnhanceNodeWithData = createVideoEnhanceNodeWithData;
  }

  if (typeof registerNodeType === 'function') {
    registerNodeType('video_enhance', {
      createFn: createVideoEnhanceNode,
      createWithDataFn: createVideoEnhanceNodeWithData
    });
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = {
      resolveEnhanceDuration: resolveEnhanceDuration,
      findVideoSourceConnection: findVideoSourceConnection,
      isUsableVideoUrl: isUsableVideoUrl,
      readErrorDetail: readErrorDetail,
      DURATIONS: DURATIONS,
      FALLBACK_POWER: FALLBACK_POWER
    };
  }
})();
