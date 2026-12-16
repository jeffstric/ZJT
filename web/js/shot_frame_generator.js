// 将相机参数转换为多角度 API 参数
function convertCameraToQwenMultiAngleParams(camera) {
  if (!camera) return null;
  return {
    horizontal_angle: camera.horizontal_angle ?? 0,
    vertical_angle: camera.vertical_angle ?? 0,
    zoom: camera.zoom ?? 5.0
  };
}

// 移除不存在角色的【【】】标记
function removeMissingCharacterMarkers(prompt, missingCharacters){
  if(!prompt || !missingCharacters || missingCharacters.size === 0){
    return prompt;
  }

  return prompt.replace(/【【([^】]+)】】/g, (match, name) => {
    const trimmedName = name.trim();
    return missingCharacters.has(trimmedName) ? trimmedName : match;
  });
}

/**
 * 收集分镜节点的角色/场景/道具参考图（公共函数）
 * 供 generateShotFrameImage 和 generateShotFrameVideo 共用
 * @param {Object} node - 分镜节点
 * @param {Object} [options] - 收集选项
 * @param {string} [options.characterSource] - 角色提取来源：默认「图片提示词 ∪ 生视频提示词」
 *   （生成分镜图链路，画面构成需要图片提示词里的全部角色）；传 'video' 时只取生视频
 *   提示词（生视频链路）——视频里没点名的角色不得带参考图与音色
 *   （ai_tools 13137：视频提示词只点名王福成，李成建因图片提示词被带成图3+音频2，
 *   优化提示词凭空多出一个角色并上传了他的音色）
 * @returns {{ referenceImageUrls: string[], promptSuffix: string[], missingCharacters: Set }}
 */
async function collectShotFrameRefImages(node, options) {
  const referenceImageUrls = [];
  const promptSuffix = [];
  const missingCharacters = new Set();
  // 精确匹配到的角色对象（含 default_voice）：供参考生视频提交时自动带入角色音色
  const voiceCharacters = [];
  // 角色参考图 URL（供「是否处理人脸」白名单：只有角色图参与人脸遮盖，道具/场景不处理）
  const characterRefUrls = [];
  let imageIndex = 1;

  // 1. 提取角色名：默认 图片提示词 ∪ 生视频提示词 中的 【【角色名】】（去重，图片提示词优先）；
  //    characterSource === 'video' 时只取生视频提示词
  const videoOnly = options && options.characterSource === 'video';
  const extractNames = function(texts) {
    const names = [];
    const pattern = /【【([^】]+)】】/g;
    texts.forEach(function(text) {
      pattern.lastIndex = 0;
      let match;
      while ((match = pattern.exec(text)) !== null) {
        const name = match[1].trim();
        if (name && names.indexOf(name) === -1) names.push(name);
      }
    });
    return names;
  };
  const characterNames = videoOnly
    ? (typeof videoShotCharacterNames === 'function'
        ? videoShotCharacterNames(node)
        : extractNames([(node.data && (node.data.videoPromptText || node.data.videoPrompt)) || '']))
    : (typeof mergeShotCharacterNames === 'function'
        ? mergeShotCharacterNames(node)
        : extractNames([
            (node.data && node.data.imagePrompt) || '',
            (node.data && (node.data.videoPromptText || node.data.videoPrompt)) || ''
          ]));

  // 2. 匹配角色并获取参考图 URL
  if (characterNames.length > 0) {
    // 如果没有 worldId，跳过角色匹配（不阻断，返回已收集的图）
    if (!state.defaultWorldId) {
      console.warn('[参考图收集] 未选择世界，跳过角色匹配');
    } else {
      const worldId = state.defaultWorldId;
      for (const characterName of characterNames) {
        try {
          const userId = localStorage.getItem('user_id') || '1';
          const authToken = localStorage.getItem('auth_token') || '';

          const response = await fetch(`/api/characters?world_id=${worldId}&page=1&page_size=100&keyword=${encodeURIComponent(characterName)}`, {
            headers: {
              'Authorization': authToken,
              'X-User-Id': userId
            }
          });

          if (response.ok) {
            const result = await response.json();
            if (result.code === 0 && result.data && Array.isArray(result.data.data)) {
              const characters = result.data.data;
              // 只按全名精确匹配。keyword 是 LIKE 模糊搜索，禁止拿第一条命中
              // 兜底（会挂错参考图）；匹配不到的角色按"不存在"处理，保留用户手选图。
              const matchedChar = characters.find(c => c.name === characterName) || null;
              if(matchedChar && matchedChar.default_voice){
                voiceCharacters.push(matchedChar);
              }
              const userSelectedCharUrl = (node.data.selectedCharRefImages && node.data.selectedCharRefImages[characterName]);
              const charRefUrl = userSelectedCharUrl || (matchedChar && matchedChar.reference_image);
              if (charRefUrl) {
                referenceImageUrls.push(charRefUrl);
                characterRefUrls.push(charRefUrl);
                const labelDesc = userSelectedCharUrl && userSelectedCharUrl !== matchedChar?.reference_image
                  ? `的${(node.data.selectedCharRefImageLabels && node.data.selectedCharRefImageLabels[characterName]) || '已选择'}` : '';
                promptSuffix.push(`图${imageIndex}是${characterName}${labelDesc}`);
                imageIndex++;
              } else {
                missingCharacters.add(characterName);
              }
            } else if (result.code === 0 && result.data && result.data.data === null) {
              missingCharacters.add(characterName);
            }
          }
        } catch (error) {
          console.error(`[参考图收集] 匹配角色 ${characterName} 失败:`, error);
        }
      }
    }
  }

  // 3. 添加场景参考图（从 node.data.refScene + state.worldLocations 获取）
  const _shotRefsLib = window.ShotFrameRefs || {};
  const refScene = node.data.refScene || {};
  if (refScene.id || refScene.name) {
    // id 可能 number/string 混存，统一字符串比较；id 缺失时按名称兜底
    const loc = (state.worldLocations || []).find(l =>
      (_shotRefsLib.sameId && _shotRefsLib.sameId(l.id, refScene.id))
      || (refScene.name && l.name === refScene.name));
    const mainRefImage = (loc && loc.reference_image) || refScene.pic || '';
    const sceneRefUrl = node.data.selectedSceneRefUrl || mainRefImage;
    if (sceneRefUrl) {
      referenceImageUrls.push(sceneRefUrl);
      const locationName = (loc && loc.name) || node.data.refScene.name || '场景';
      const isCustomSelection = node.data.selectedSceneRefUrl && node.data.selectedSceneRefUrl !== mainRefImage;
      const angleLabel = isCustomSelection ? (node.data.selectedSceneRefLabel || '已选择角度') : '';
      promptSuffix.push(`图${imageIndex}是${locationName}所在地点${angleLabel ? '(' + angleLabel + ')' : ''}`);
      imageIndex++;
    }
  }

  // 4. 添加道具参考图（从 node.data.refProps + state.worldProps 获取）
  const refProps = node.data.refProps || [];
  for (const refProp of refProps) {
    // db id / 脚本 id 可能 number/string 混存，统一字符串比较；再按名称兜底
    const worldProp = (state.worldProps || []).find(p =>
      (_shotRefsLib.sameId && _shotRefsLib.sameId(p.id, refProp.props_db_id))
      || (_shotRefsLib.sameId && _shotRefsLib.sameId(p.id, refProp.id))
      || (refProp.name && p.name === refProp.name));
    const refImage = (worldProp && worldProp.reference_image) || refProp.reference_image || '';
    if (refImage) {
      referenceImageUrls.push(refImage);
      const propName = (worldProp && worldProp.name) || refProp.name;
      promptSuffix.push(`图${imageIndex}是${propName}`);
      imageIndex++;
    }
  }

  // 5. 裁剪超限图片（根据 max_multi_ref_images 配置）
  const videoModel = node.data.videoModel || 'wan22';
  const modelConfig = window.TaskConfig?.getModelConfigs()?.[videoModel];
  const maxRefImages = modelConfig?.max_multi_ref_images || 5;
  if (typeof truncateRefCollection === 'function') {
    truncateRefCollection(referenceImageUrls, promptSuffix, maxRefImages);
  } else if (referenceImageUrls.length > maxRefImages) {
    referenceImageUrls.length = maxRefImages;
    if (promptSuffix.length > maxRefImages) promptSuffix.length = maxRefImages;
  }

  return { referenceImageUrls, promptSuffix, missingCharacters, voiceCharacters, characterRefUrls };
}

// 生成分镜图功能
async function generateShotFrameImage(nodeId, node){
  console.log('[生成分镜图] 函数被调用, nodeId:', nodeId, 'node:', node);
  console.log('[生成分镜图] 当前 state.defaultWorldId:', state.defaultWorldId);
  
  const generateBtn = document.querySelector(`.node[data-node-id="${nodeId}"] .shot-frame-generate-btn`);
  if(!generateBtn){
    console.error('[生成分镜图] 未找到生成按钮');
    return;
  }
  
  generateBtn.disabled = true;
  generateBtn.textContent = '处理中...';
  // 新一轮生成开始，清除上次失败原因（避免生成成功后重载，过期错误与新图同显；
  // 与 image_node.js / image_to_video_node.js 同约定）
  if(node) node.data.lastError = '';

  try {
    let imagePrompt = node.data.imagePrompt || '';
    console.log('[生成分镜图] 图片提示词:', imagePrompt);
    if(!imagePrompt){
      showToast('图片提示词不能为空', 'warning');
      return;
    }

    // 共享资产库 @资产:{id} token 提交前还原为 markdown 图片（见
    // web/js/asset_library.js）。分镜节点的图片/视频提示词放大窗口均挂
    // 资产条目下拉，此处不还原则后端只能看到字面 token 无图片上下文
    if (window.AssetLibrary && imagePrompt.indexOf(window.AssetLibrary.MENTION_PREFIX) >= 0) {
      imagePrompt = await window.AssetLibrary.resolveMentionTokens(imagePrompt);
    }
    
    // 1. 收集参考图（角色/场景/道具）
    const characterNames = typeof mergeShotCharacterNames === 'function'
      ? mergeShotCharacterNames(node)
      : [];
    if(characterNames.length > 0){
      showToast(`检测到${characterNames.length}个角色，正在匹配...`, 'info');
    }

    const { referenceImageUrls, promptSuffix, missingCharacters } = await collectShotFrameRefImages(node);

    // 提示词中的角色在角色库查不到：可见提示（不再静默剥标记），
    // 引导用户先入库/改名，避免生成的画面缺少该角色参考导致形象不一致
    if (missingCharacters.size > 0) {
      showToast(`角色 ${Array.from(missingCharacters).join('、')} 不在角色库中，已移除其标记并将跳过对应参考图`, 'warning');
    }

    // 移除不存在角色的标记
    const sanitizedPrompt = removeMissingCharacterMarkers(imagePrompt, missingCharacters);
    if(sanitizedPrompt !== imagePrompt){
      imagePrompt = sanitizedPrompt;
      node.data.imagePrompt = sanitizedPrompt;
      const promptTextarea = document.querySelector(`.node[data-node-id=”${nodeId}”] .shot-frame-image-prompt`);
      if(promptTextarea){
        promptTextarea.value = sanitizedPrompt;
      }
    }

    // 2. 构建最终提示词
    let finalPrompt = imagePrompt;

    if(promptSuffix.length > 0){
      finalPrompt = `${imagePrompt}\n\n${promptSuffix.join('，')}。`;
    }
    
    // 4.5. 添加画风文字描述
    if(state.style && state.style.name){
      finalPrompt = `${finalPrompt}\n\n图片风格：${state.style.name}`;
    }

    // 5. 确定使用哪个API（图片编辑或文生图）
    const userId = localStorage.getItem('user_id');
    const authToken = localStorage.getItem('auth_token') || '';
    const canvasRatio = state.ratio || '16:9';
    const ratio = canvasRatio;

    let res;
    if(referenceImageUrls.length === 0){
      // 没有参考图，使用文生图API
      generateBtn.textContent = '生成中...';
      showToast('未找到参考图，使用文生图模式生成...', 'info');

      const form = new FormData();
      form.append('prompt', finalPrompt);
      form.append('aspect_ratio', ratio);
      form.append('count', node.data.drawCount || 1);

      // 根据 model 获取 task_id
      const modelKey = node.data.model || 'gemini-2.5-flash-image-preview';
      const taskId = TaskConfig.getTaskIdByKey(modelKey, 'text_to_image');
      if(!taskId){
        throw new Error(`未找到模型 ${modelKey} 对应的任务配置`);
      }
      form.append('task_id', taskId);

      if(userId){
        form.append('user_id', userId);
      }
      if(authToken){
        form.append('auth_token', authToken);
      }

      res = await authPostForm('/api/text-to-image', form);
    } else {
      // 有参考图，使用普通图片编辑API（使用用户所选模型）
      // 5.5. 根据模型限制参考图数量
      const modelKey2 = node.data.model || 'gemini-2.5-flash-image-preview';
      const MAX_REFERENCE_IMAGES = modelKey2 === 'nano-banana' ? 5 : 14;
      if(referenceImageUrls.length > MAX_REFERENCE_IMAGES){
        console.warn(`参考图数量 ${referenceImageUrls.length} 超过限制 ${MAX_REFERENCE_IMAGES}，将只使用前 ${MAX_REFERENCE_IMAGES} 张`);
        referenceImageUrls.splice(MAX_REFERENCE_IMAGES);
        promptSuffix.splice(MAX_REFERENCE_IMAGES);
        showToast(`参考图数量超过${MAX_REFERENCE_IMAGES}张，已自动限制为${MAX_REFERENCE_IMAGES}张`, 'warning');
      }

      generateBtn.textContent = '生成中...';
      showToast(`找到${referenceImageUrls.length}张参考图，开始生成...`, 'info');

      const form = new FormData();

      // 直接传递参考图 URL 列表
      form.append('ref_image_urls', referenceImageUrls.join(','));

      form.append('prompt', finalPrompt);
      form.append('ratio', ratio);
      form.append('count', node.data.drawCount || 1);

      // 根据 model 获取 task_id（modelKey2 已在上面声明）
      const taskId2 = TaskConfig.getTaskIdByKey(modelKey2, 'image_edit');
      if(!taskId2){
        throw new Error(`未找到模型 ${modelKey2} 对应的任务配置`);
      }
      form.append('task_id', taskId2);

      if(userId){
        form.append('user_id', userId);
      }
      if(authToken){
        form.append('auth_token', authToken);
      }

      res = await authPostForm('/api/image-edit', form);
    }

    const data = await res.json();
    if(!data.project_ids || data.project_ids.length === 0){
      throw new Error(extractApiErrorMessage(data, res));
    }
    
    // 7. 保存 project_ids 并立即创建图片节点
    node.data.projectIds = data.project_ids;
    showToast('任务已提交，正在生成分镜图...', 'info');
    
    // 立即创建对应数量的图片节点并绑定 project_id
    const createdImageNodeIds = [];
    const projectIds = data.project_ids;
    const imageCount = projectIds.length;
    
    for(let i = 0; i < imageCount; i++){
      const offsetY = i * 280;
      const newNodeId = createImageNode({
        x: node.x + 380,
        y: node.y + offsetY,
        checkCollision: true,
        // 结果节点携带生成提示词：下游连线（如 360 全景）可自动适配提示词
        data: { prompt: finalPrompt }
      });
      
      const newNode = state.nodes.find(n => n.id === newNodeId);
      if(newNode){
        newNode.data.name = imageCount > 1 ? `分镜图${i + 1}` : '分镜图';
        newNode.data.project_id = projectIds[i] || projectIds[0];
        newNode.title = newNode.data.name;
        // 结果节点显示「生成中」占位（含查看状态时间轴按钮）
        if(window.AiToolTimeline) window.AiToolTimeline.markNodeGenerating(newNodeId);
        
        // 更新节点标题显示
        const canvasEl = document.getElementById('canvas');
        const newNodeEl = canvasEl ? canvasEl.querySelector(`.node[data-node-id="${newNodeId}"]`) : null;
        if(newNodeEl){
          const titleEl = newNodeEl.querySelector('.node-title');
          if(titleEl) titleEl.textContent = newNode.title;
        }
        
        // 创建从分镜节点到图片节点的连接
        state.connections.push({
          id: state.nextConnId++,
          from: nodeId,
          to: newNodeId
        });
        
        createdImageNodeIds.push(newNodeId);
        console.log(`[分镜图] 创建图片节点 ${newNodeId} 并绑定 project_id:`, newNode.data.project_id);
      }
    }
    
    // 重新渲染连接线
    renderAllConnections();
    renderMinimap();
    
    // 轮询任务状态,更新图片URL
    pollVideoStatus(
      data.project_ids,
      (progressText) => {
        generateBtn.textContent = progressText;
      },
      (statusResult) => {
        console.log('Shot frame generation status result:', statusResult);
        
        // 从 tasks 数组中提取结果
        let imageUrls = [];
        if(statusResult.tasks && Array.isArray(statusResult.tasks)){
          // 多任务或单任务包装格式
          imageUrls = statusResult.tasks
            .filter(task => task.status === 'SUCCESS' && task.result)
            .map(task => normalizeVideoUrl(task.result))
            .filter(Boolean);
        } else {
          // 直接从 statusResult 提取
          const rawResults = extractResultsArray(statusResult);
          imageUrls = Array.isArray(rawResults)
            ? rawResults.map(normalizeVideoUrl).filter(Boolean)
            : [];
        }
        
        console.log('Extracted image URLs:', imageUrls);
        
        if(imageUrls.length === 0){
          console.error('No image URLs found in result');
          showToast('生成成功，但未获取到图片地址', 'error');
          generateBtn.disabled = false;
          generateBtn.textContent = '生成分镜图';
          return;
        }
        
        // 更新已创建的图片节点的URL和预览
        imageUrls.forEach((imageUrl, index) => {
          if(index >= createdImageNodeIds.length) return;
          
          const imageNodeId = createdImageNodeIds[index];
          const imageNode = state.nodes.find(n => n.id === imageNodeId);
          
          if(imageNode){
            const normalizedUrl = normalizeImageUrl(imageUrl);
            imageNode.data.url = normalizedUrl;
            imageNode.data.preview = normalizedUrl;
            
            // 更新节点显示
            const canvasEl = document.getElementById('canvas');
            const imageNodeEl = canvasEl ? canvasEl.querySelector(`.node[data-node-id="${imageNodeId}"]`) : null;
            if(imageNodeEl){
              const previewImg = imageNodeEl.querySelector('.image-preview');
              const previewRow = imageNodeEl.querySelector('.image-preview-row');
              if(previewImg && previewRow){
                previewImg.src = proxyImageUrl(imageUrl);
                previewRow.style.display = 'flex';
              }
              // 图片已到位：隐藏「生成中」占位
              if(window.AiToolTimeline) window.AiToolTimeline.settleNodeResult(imageNode);
            }
            
            console.log(`[分镜图] 更新图片节点 ${imageNodeId} URL:`, imageUrl);
          }
        });
        
        // 自动为视频节点选择首帧图片（如果视频首帧不存在）
        const connectedVideoNodes = state.connections
          .filter(c => c.from === nodeId)
          .map(c => state.nodes.find(n => n.id === c.to))
          .filter(n => n && n.type === 'video');
        
        if(connectedVideoNodes.length > 0 && createdImageNodeIds.length > 0){
          connectedVideoNodes.forEach(videoNode => {
            // 检查该视频节点是否已有首帧连接
            const hasFirstFrame = state.firstFrameConnections.some(fc => fc.to === videoNode.id);
            if(!hasFirstFrame){
              // 随机选择一个图片节点作为首帧
              const randomImageNodeId = createdImageNodeIds[Math.floor(Math.random() * createdImageNodeIds.length)];
              state.firstFrameConnections.push({
                id: state.nextFirstFrameConnId++,
                from: randomImageNodeId,
                to: videoNode.id
              });
              console.log(`Auto-selected image node ${randomImageNodeId} as first frame for video node ${videoNode.id}`);
            }
          });
        }
        
        // 重新渲染连接线
        renderAllConnections();
        
        // 更新分镜节点的预览图
        if(node.updatePreview){
          node.updatePreview();
        }
        
        // 通知分镜节点：新分镜图已生成（caret 角标/脉冲提醒 + 菜单最新置顶）
        if(typeof node.notifyNewImages === 'function' && createdImageNodeIds.length > 0){
          node.notifyNewImages(createdImageNodeIds);
        }

        // 分镜图生成成功后自动跟随创建导演台节点（不打开编辑器）：
        // 分镜帧携带 3D 空间数据（分镜级代码或布景世界）且尚未关联导演台时，
        // 与分镜图一并落画布，保证 3D 场景/人偶可追溯（幂等：已关联不重建）
        if (typeof window.createDirectorStageFromShotFrame === 'function'
            && typeof window.shotFrameHasSpatialCode === 'function'
            && window.shotFrameHasSpatialCode(node)
            && !(typeof window.shotFrameDirectorLinked === 'function'
                 && window.shotFrameDirectorLinked(node))) {
          window.createDirectorStageFromShotFrame(node.id, { open: false });
        }

        generateBtn.disabled = false;
        generateBtn.textContent = '生成分镜图';
        showToast(`分镜图生成成功！已创建 ${imageUrls.length} 个图片节点`, 'success');
        
        safeAutoSave()
      },
      (error) => {
        const displayError = (typeof truncateErrorMessage === 'function')
          ? truncateErrorMessage(error)
          : error;
        showToast(`生成失败: ${displayError}`, 'error');
        if(node) node.data.lastError = String(displayError || error || '');
        generateBtn.disabled = false;
        generateBtn.textContent = '生成分镜图';
      }
    );
    
  } catch(error){
    console.error('生成分镜图失败:', error);
    const raw = error.message || error;
    const displayError = (typeof truncateErrorMessage === 'function')
      ? truncateErrorMessage(raw)
      : raw;
    showToast(`生成失败: ${displayError}`, 'error');
    if(node) node.data.lastError = String(displayError || raw || '');
    generateBtn.disabled = false;
    generateBtn.textContent = '生成分镜图';
  }
}
