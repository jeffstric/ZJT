  const routes = [
    { path: '/', name: 'list', component: ListPage },
    { path: '/image-edit', name: 'image-edit', component: ImageEdit },
    { path: '/text-to-image', name: 'text-to-image', component: TextToImage },
    { path: '/ai-video-gen', name: 'ai-video-gen', component: AIVideoGen },
    { path: '/image-to-video', name: 'image-to-video', component: ImageToVideo },
    { path: '/ai-script-gen', name: 'ai-script-gen', component: AIScriptGen },
    { path: '/video-enhance', name: 'video-enhance', component: VideoEnhance },
    { path: '/video-edit', name: 'video-edit', component: VideoEdit },
    { path: '/audio-generate', name: 'audio-generate', component: AudioGenerate },
    { path: '/digital-human', name: 'digital-human', component: DigitalHuman },
    { path: '/skill-config', name: 'skill-config', component: SkillConfig }
  ];
  const router = VueRouter.createRouter({
    history: VueRouter.createWebHistory(),
    routes,
  });

  const App = {
    data(){ return { 
      tools: [
        {name:'图片编辑', path:'/image-edit'},
        {name:'AI视频生成', path:'/ai-video-gen'},
        {name:'图片生成视频', path:'/image-to-video'},
        {name:'智能图片生成视频', path:'/ai-script-gen'},
        {name:'小红书笔记修改', path:'http://ssh.perseids.cn:15678/form/8cd1955c-5cf6-4111-a3a4-406001d7e3b2'}
      ],
      authToken: '',
      // HttpOnly cookie 仍由服务端下发（备份通道）。兼容期登录态以
      // localStorage.auth_token（this.authToken）为准，cookieSession 仅作
      // 探测标记，不再单独当作完整登录（JS 读不到 cookie，Form 调用点会空 token）。
      cookieSession: false,
      userPhone: '',
      userEmail: '',
      inviteCode: '',
      computingPower: null,
      invitationStats: null,
      // 佣金中心（商业版；社区版接口403自动隐藏）
      showCommission: false,
      commissionSummary: { available: 0, frozen: 0, withdrawn: 0, total: 0 },
      commissionRate: 0,
      commissionRateInput: 0,
      maxCommissionRate: 50,
      commissionRecords: [],
      commissionWithdrawals: [],
      commissionSaving: false,
      // 提现表单
      showWithdrawForm: false,
      withdrawForm: { method: 'alipay', alipay_account: '', bank_card_no: '', bank_account_name: '', bank_name: '', apply_note: '' },
      commissionWithdrawing: false,
      showLoginModal: false,
      showInviteModal: false,
      channelLevel: 0,
      showChannelApplyModal: false,
      // 渠道推广申请弹窗中的客服微信二维码（server-config 下发，可配置覆盖）
      customerServiceQrUrl: '/files/二维码.jpg',
      showComputingPowerLogsModal: false,
      showRechargePowerModal: false,
      showFeedbackModal: false,
      showWechatChannelsModal: false,
      // 页脚社交图标 / 意见反馈（server-config；默认 true 保持社区版行为）
      showSocialIcons: true,
      showFeedbackQr: true,
      feedbackQrUrl: '/files/二维码.jpg',
      // 官方微信群引导
      wxGroupGuideEnabled: false,
      wxGroupQrUrl: '',           // 配置中的原始地址（可能是远端 http）
      wxGroupQrProxyPath: '/api/system/wx-group-qr',
      showWxGroupSoftPanel: false,
      showWxGroupModal: false,
      wxGroupDontShowAgain: false,
      _wxGroupSoftTimer: null,
      authMode: 'login', // 'login' or 'register'
      loginForm: {
        phone: '',
        password: '',
        termsAgreed: false
      },
      loginLoading: false,
      loginError: '',
      registerForm: {
        phone: '',
        email: '',
        code: '',
        password: '',
        inviteCode: '',
        termsAgreed: false
      },
      registerType: 'phone',
      registerLoading: false,
      registerError: '',
      codeSending: false,
      codeCountdown: 0,
      countdownTimer: null,
      resetForm: {
        phone: '',
        email: '',
        code: '',
        newPassword: '',
        confirmPassword: ''
      },
      resetType: 'phone',
      resetLoading: false,
      resetError: '',
      resetCodeSending: false,
      resetCodeCountdown: 0,
      resetCountdownTimer: null,
      loginShowTerms: false,
      userId: '',
      showTermsModal: false,
      termsContent: '',
      showWechatGuideModal: false,
      rechargePackages: [],
      rechargePackagesLoading: false,
      selectedPackage: null,
      paymentLoading: false,
      paymentQrCode: '',
      paymentOrderId: '',
      paymentError: '',
      // 月度订阅（微信委托代扣·周期扣费）
      rechargeTab: 'subscription',     // 'power' 算力充值 | 'subscription' 月度订阅（默认月度订阅）
      subscriptionPlans: [],
      subscriptionPlansLoading: false,
      subscriptionStatus: null,        // {subscribed, status, plan, current_period_end, next_deduct_date, pending_plan}
      selectedSubPlan: null,
      lastOrderIsUpgrade: false,       // 最近一笔订阅订单是否为套餐升级单（支付成功提示用）
      subAgreed: false,
      // 支付面板底部超出 #rechargeModal 可视区（屏幕不够高被遮挡）才值得显示引导浮条；
      // 面板已完整露出时提醒反而碍事。由 updateSubPayHint 在选中套餐/滚动/勾选后测量
      subPayPanelHidden: false,
      subAgreementError: false,
      subPaymentLoading: false,
      subPaymentError: '',
      subQrCode: '',
      subNativeCodeUrl: '',
      subOrderId: '',
      _subPayTimer: null,   // Native 扫码支付轮询定时器（支付成功自动提示用）
      subCancelling: false,
      subStatusPolling: false,         // 订阅状态轻量轮询进行中（支付/签约确认后状态翻转即停）
      introDealPhase: '',       // '' | price | slash | power | done；入门版首期优惠动画
      _introDealTimer: null,
      _introDealGen: 0,
      wechatOpenid: '',
      userIp: '',
      nativeCodeUrl: '',
      showAdminSwitchModal: false,
      adminSwitchToken: '',
      adminSwitchPhone: '',
      adminSwitchUserId: '',
      adminSwitchLoading: false,
      adminSwitchError: '',
      adminSwitchSuccess: '',
      isAdminMode: false,
      userRole: '',
      // 分组管理员标记（/api/user/role 带出）：首页据此对分组管理员也显示「管理后台」入口
      isGroupAdmin: false,
      // 用户昵称（/api/user/role 带出；空=未取到，顶栏回退打码账号）
      nickname: '',
      // 模式选择相关
      showModeSelectModal: false,
      creationMode: '',
      // 本地模式配置
      isLocal: false,
      // 邮箱功能开关
      emailEnabled: false,
      // CAPTCHA 人机验证
      captchaEnabled: false,
      captchaPrefix: '',
      captchaSceneId: '',
      captchaInstance: null,
      captchaAction: null,  // 'register_code' | 'reset_code'
      captchaVerifyParam: null,
      // 网站底部配置
      footerConfig: {
        copyright: '',
        icp_number: '',
        icp_url: 'https://beian.miit.gov.cn/',
        police_number: '',
        police_url: ''
      },
      // 用户设置模态框
      showUserSettingsModalFlag: false,
      userSettingsLoading: false,
      userSettingsError: '',
      userSettingsSuccess: '',
      userSettingsTab: 'preferences', // 'profile' | 'preferences' | 'creationDefaults' | 'apitoken' | 'aigc'
      // AIGC 显式标识（明水印）全局开关（用户设置"内容标识"tab）
      aigcWatermarkOff: false,      // true=用户已全局关闭明水印（scope=user opt-out 生效中）
      aigcOptOutLoading: false,
      aigcOptOutError: '',
      aigcOptOutSuccess: '',
      // 个人资料（昵称）编辑
      nicknameInput: '',
      profileSaving: false,
      profileError: '',
      profileSuccess: '',
      // 用户偏好数据
      userPreferences: {},
      userPreferenceLocks: {},
      availableImplementations: {},
      isCommunityEdition: false,
      isEditionLoaded: false,
      zjtTokenEnabled: false, // 管理员是否开启了智剧通Token
      // 自动替换实现方价格差异上限（用户级开关，失败换供应商时限制价格差异）
      retryPriceToleranceEnabled: false,
      retryPriceToleranceThreshold: 130,
      retryPriceToleranceSaving: false,
      // 创作偏好（剧本/营销世界默认 LLM + 生图；与 CLI media_pref 隔离）
      creationDefaultsLoading: false,
      creationDefaultsError: '',
      creationDefaultsSuccess: '',
      creationDefaultsWorlds: [],
      creationDefaultsWorldId: null,
      creationDefaultsLlmOptions: [],
      creationDefaultsImageOptions: [],
      creationDefaultsLlmKey: '',
      creationDefaultsImageTaskId: '',
      creationDefaultsSaving: { llm: false, image: false },
      creationDefaultsSaved: { llm: false, image: false },
      _creationDefaultsSuccessTimer: null,
      creationDefaultsModelsLoaded: false,
      // API Token 数据
      apiTokenData: {
        has_token: false,
        token: ''
      },
      apiTokenLoading: false,
      apiTokenError: '',
      apiTokenNewToken: '', // 仅在生成时显示一次
      // 签到相关
      checkinStatus: { checked_in_today: false, streak_days: 0, checkin_enabled: true, base_reward: 10, days_to_next_reward: null, next_reward_amount: null },
      checkinLoading: false,
      checkinToast: { show: false, reward: 0, streak_days: 0, nextRewardText: '' },
      checkinToastTimer: null,
      showAgentConnectionModal: false,
      agentConnectionTab: 'connection', // connection | cliMediaPref
      agentConnectionLoading: false,
      agentConnectionError: '',
      agentConnectionCopied: false,
      agentConnectionInfo: null,
      agentConnectionText: '',
      // CLI 媒体模型偏好（storyboard_cli surface）
      cliMediaPrefLoading: false,
      cliMediaPrefError: '',
      cliMediaPrefSuccess: '',
      cliMediaPrefWorlds: [],
      cliMediaPrefWorldId: null,
      cliMediaPrefProfiles: {},
      cliMediaPrefSelected: {},
      cliMediaPrefModels: {},
      cliMediaPrefSaving: {},
      cliMediaPrefSaved: {},
      cliMediaPrefRowError: {},
      // 已保存生效值不在当前可用模型列表（驱动未配置/被停用）时的警示：
      // 下拉会回退展示推荐模型，但该回退值并未保存，必须提示用户重新选择
      cliMediaPrefInvalidValue: {},
      cliMediaPrefModelsLoaded: false,
      _cliMediaPrefModelsCache: null,
      _cliMediaPrefSuccessTimer: null,
      cliMediaPrefGroups: [
        {
          key: 'image',
          title: '图片',
          slots: [
            {
              key: 'image.text_to_image',
              mediaType: 'image',
              mode: 'text_to_image',
              label: '文生图',
              hint: '只根据文字生成图片',
              modelListKey: 'text_to_image_models',
              fallbackListKey: 'image_models',
            },
            {
              key: 'image.image_edit',
              mediaType: 'image',
              mode: 'image_edit',
              label: '图片编辑',
              hint: '有参考图时改图、修图',
              modelListKey: 'image_edit_models',
              fallbackListKey: 'image_models',
            },
          ],
        },
        {
          key: 'video',
          title: '视频',
          slots: [
            {
              key: 'video.text_to_video',
              mediaType: 'video',
              mode: 'text_to_video',
              label: '文生视频',
              hint: '只根据文字生成视频',
              modelListKey: 'text_to_video_models',
              fallbackListKey: 'video_models',
            },
            {
              key: 'video.image_to_video',
              mediaType: 'video',
              mode: 'image_to_video',
              label: '图生视频',
              hint: '用首帧图片生成视频',
              modelListKey: 'image_to_video_models',
              fallbackListKey: 'video_models',
              firstLastFrameOnly: true,
            },
            {
              key: 'video.reference_to_video',
              mediaType: 'video',
              mode: 'reference_to_video',
              label: '参考视频',
              hint: '用多张参考图或音视频素材',
              modelListKey: 'image_to_video_models',
              fallbackListKey: 'video_models',
              referenceOnly: true,
            },
          ],
        },
      ],
    } },
    mounted() {
      // Extract auth_token from URL query parameters at app level
      const urlParams = new URLSearchParams(window.location.search);
      
      // 优先处理 login=1 参数（通常表示认证过期需要重新登录）
      if (urlParams.get('login') === '1') {
        // 不再无条件清除本地认证信息：误报 401 也会跳到这里，token 可能仍然有效。
        // 本地有 token 时在下方恢复逻辑后做一次主动校验（verifyAuthTokenOnLoginEntry），确证失效才清理。

        // 处理登录后跳转的目标路径（仅允许路径，不允许完整URL）
        const redirectUrl = urlParams.get('redirect_url');
        if (redirectUrl) {
          // 验证是否为有效的路径（不包含协议和域名）
          if (!redirectUrl.includes('://') && !redirectUrl.includes('//')) {
            // 确保路径以 / 开头
            const targetPath = redirectUrl.startsWith('/') ? redirectUrl : '/' + redirectUrl;
            localStorage.setItem('redirect_after_login', targetPath);
          }
        }
      }

      // ?aigc_tab=1：营销智能体等页面"查看内容标识设置"直达入口（AIGC 明水印合规引导）。
      // 此处仅暂存标记，登录态就绪后由 maybeOpenPendingAigcSettings 打开设置弹窗。
      if (urlParams.get('aigc_tab') === '1') {
        sessionStorage.setItem('pending_aigc_settings', '1');
      }

      this.authToken = urlParams.get('auth_token') || '';
      this.userPhone = urlParams.get('phone') || '';
      this.userEmail = urlParams.get('email') || '';
      this.userId = urlParams.get('user_id') || '';
      this.inviteCode = urlParams.get('invite_code') || '';
      
      // 处理微信授权回调
      const wechatCode = urlParams.get('code');
      if (wechatCode) {
        this.handleWechatAuthCallback(wechatCode);
      }
      
      if (this.authToken) {
        localStorage.removeItem('auth_token');
        localStorage.removeItem('phone');
        localStorage.removeItem('email');
        localStorage.removeItem('user_id');
        localStorage.removeItem('invite_code');
        // Store in localStorage for persistence across sessions
        localStorage.setItem('auth_token', this.authToken);
        localStorage.setItem('phone', this.userPhone);
        localStorage.setItem('email', this.userEmail);
        localStorage.setItem('user_id', this.userId);
        localStorage.setItem('invite_code', this.inviteCode);
      } else {
        // Try to restore from localStorage
        this.authToken = localStorage.getItem('auth_token') || '';
        this.userPhone = localStorage.getItem('phone') || '';
        this.userEmail = localStorage.getItem('email') || '';
        this.userId = localStorage.getItem('user_id') || '';
        // URL 带的邀请码优先，localStorage 仅兜底（避免未登录时被空值覆盖、丢失 URL 邀请码）
        this.inviteCode = this.inviteCode || localStorage.getItem('invite_code') || '';
      }

      // login=1 进入且本地仍有 token：主动校验一次（async，不阻塞 mounted），确证失效才清理登录态并弹登录框
      if (urlParams.get('login') === '1' && this.authToken) {
        this.verifyAuthTokenOnLoginEntry();
      }

      // URL/本地存储带有的邀请码，自动代入注册表单（支持 ?invite_code=xxx 打开即带入）
      if (this.inviteCode) {
        this.registerForm.inviteCode = this.inviteCode;
      }

      // 尝试从localStorage恢复openid
      this.wechatOpenid = localStorage.getItem('wechat_openid') || '';

      // 获取服务器配置（is_local）
      this.fetchServerConfig();

      // 获取用户IP地址
      this.fetchUserIp();
      
      // Fetch computing power if logged in（兼容期：有 JS 可读 token 才算完整登录）
      if (this.authToken) {
        this.fetchComputingPower();
        this.fetchUserRole();
        this.fetchCheckinStatus();
        this.fetchChannelLevel();
        // ?aigc_tab=1 直达：已登录则立即打开"内容标识"设置
        this.maybeOpenPendingAigcSettings();
      } else {
        // 无 localStorage token：即使 HttpOnly cookie 仍有效，也无法填 Form/JSON
        // 调用点。probe 若发现 cookie 有效则强制重新登录以完成双写；
        // ?login=1 / redirect_after_login 在 cookie 也无效时才由 onInvalid 弹框。
        const redirectAfterLogin = localStorage.getItem('redirect_after_login');
        const isLoginEntry = urlParams.get('login') === '1' || !!redirectAfterLogin;
        this.probeCookieSession(isLoginEntry ? () => { this.showLoginModal = true; } : null);
      }
      
      // Load terms of service
      this.loadTermsContent();

      // 监听语言切换事件，重新加载对应语言的服务条款
      this._localeChangedHandler = (data) => {
        this.loadTermsContent();
      };
      if (window.ZJTi18n) {
        window.ZJTi18n.on('locale-changed', this._localeChangedHandler);
      }

      // 设置 axios 响应拦截器，全局处理认证错误
      this._axiosInterceptorId = axios.interceptors.response.use(
        response => response,
        error => {
          // 调用认证错误处理方法
          this.handleAuthError(error);
          // 继续抛出错误，让各个接口的 catch 也能处理
          return Promise.reject(error);
        }
      );

      // 添加管理员快捷键监听 (Ctrl+Shift+A)
      this._adminKeyHandler = (e) => {
        if (e.ctrlKey && e.shiftKey && e.key === 'A') {
          e.preventDefault();
          this.showAdminSwitchModal = true;
        }
      };
      document.addEventListener('keydown', this._adminKeyHandler);
      
      // 检查是否处于管理员模式
      this.isAdminMode = localStorage.getItem('admin_mode') === 'true';

      // 已登录用户检查创作模式
      if (this.authToken && (this.userPhone || this.userEmail)) {
        this.checkCreationMode();
      }

      // 窗口尺寸/屏幕旋转改变充值弹窗可视高度，浮条显隐需重测
      this._subPayHintResizeHandler = () => { this.updateSubPayHint(); };
      window.addEventListener('resize', this._subPayHintResizeHandler);
    },
    computed: {
      route(){ return this.$route },
      mainTitle(){
        if (this.route.name === 'list') return (window.__BRANDING_SITE_NAME__ || '智剧通');
        if (this.route.name === 'image-edit') return this.$t('page_title_image_edit');
        if (this.route.name === 'ai-video-gen') return this.$t('page_title_ai_video_gen');
        if (this.route.name === 'image-to-video') return this.$t('page_title_image_to_video');
        if (this.route.name === 'ai-script-gen') return this.$t('page_title_ai_script_gen');
        if (this.route.name === 'video-enhance') return this.$t('page_title_video_enhance');
        if (this.route.name === 'video-edit') return this.$t('page_title_video_edit');
        if (this.route.name === 'audio-generate') return this.$t('page_title_audio_generate');
        return this.$t('page_title_ai_tools');
      },
      isLoggedIn() {
        // 兼容期：完整登录必须有 JS 可读 token（双写后的 localStorage）。
        // cookieSession 不再单独放行——否则入口能进、生成/扣费空 token。
        return !!(this.authToken && (this.userPhone || this.userEmail));
      },
      // 商业版且管理员未开启渠道佣金时，展示「申请开通渠道推广」；本地部署（is_local）不展示
      showChannelApplyEntry() {
        return this.isEditionLoaded && !this.isCommunityEdition && !this.isLocal && Number(this.channelLevel || 0) < 2;
      },
      // 佣金中心仅管理员开启渠道佣金后可见
      showCommissionPanel() {
        return !this.isCommunityEdition && this.showCommission && Number(this.channelLevel || 0) >= 2;
      },
      retryPriceToleranceExample() {
        const threshold = Number(this.retryPriceToleranceThreshold);
        if (!Number.isInteger(threshold) || threshold < 10) return null;
        const multiplier = 1 + threshold / 100;
        const format = value => String(Number(value.toFixed(2)));
        return {
          multiplier: format(multiplier),
          maxPower: format(multiplier * 10),
        };
      },
      /**
       * 实际用于 <img src> 的二维码地址：
       * - 页面为 HTTPS 且配置为 http:// 外链时，走后端同源代理，避免混合内容拦截
       * - 同源相对路径 / http 页面下的 http 图：直接使用
       */
      wxGroupQrDisplayUrl() {
        return this.resolveWxGroupQrDisplayUrl(this.wxGroupQrUrl);
      },
      // 渠道佣金说明：把 /api/commission/summary 下发的 tiers 拼成「名称 付¥实付→¥佣金」文本
      commissionTierText() {
        const tiers = (this.commissionSummary && this.commissionSummary.tiers) || {};
        const fmt = (list, stripPrefix) => (list || [])
          .map(t => {
            const name = stripPrefix ? String(t.name || '').replace(stripPrefix, '') : (t.name || '');
            const cash = `¥${Number(t.cash || 0).toFixed(2)}`;
            // price = 下线实际付款金额；旧后端无该字段时只显示佣金金额
            return t.price != null ? `${name} 付¥${Number(t.price)}→${cash}` : `${name} ${cash}`;
          })
          .join(' · ');
        return {
          subscription: fmt(tiers.subscription, /^订阅/),
          recharge: fmt(tiers.recharge, ''),
        };
      },
      // 生效中/升级中可升级的更高套餐（无需退订，低→高）
      // ⚠️ 必须留在 computed：模板以属性方式引用（upgradePlans.length / v-for="plan in upgradePlans"），
      // 放 methods 时引用得到函数对象，.length 为形参个数恒为 0（falsy），升级区块永不渲染
      upgradePlans() {
        const status = this.subscriptionStatus;
        if (!status || !['active', 'upgrading'].includes(status.status)) return [];
        const currentPlanId = status.plan && status.plan.plan_id;
        if (!currentPlanId) return [];
        return (this.subscriptionPlans || []).filter(p => Number(p.plan_id) > Number(currentPlanId));
      },

      // 当前选中的套餐是否为升级单（高于当前生效套餐）
      isUpgradeMode() {
        const currentPlanId = this.subscriptionStatus && this.subscriptionStatus.plan && this.subscriptionStatus.plan.plan_id;
        return !!(this.selectedSubPlan && currentPlanId && Number(this.selectedSubPlan.plan_id) > Number(currentPlanId));
      },

      // 首订加赠资格（后端按"无历史成功签约合约"判定）：false 时套餐卡片/支付面板不展示「首期订阅加赠」
      subFirstBonusEligible() {
        const status = this.subscriptionStatus;
        return !status || status.first_bonus_eligible !== false;
      },

      // 入门版首期动画进行中（价格砸下 / 算力 +40），用来压暗其他档
      introDealActive() {
        return this.introDealPhase === 'price' || this.introDealPhase === 'slash' || this.introDealPhase === 'power';
      },

      // 顶栏主显示名：昵称优先，未取到昵称时回退打码账号
      displayName() {
        return this.nickname || this.maskedPhone;
      },

      maskedPhone() {
        // 邮箱用户显示掩码后的邮箱
        if (!this.userPhone && this.userEmail) {
          return this.maskEmail(this.userEmail);
        }
        if (!this.userPhone || this.userPhone.length !== 11) {
          // 如果有邮箱则显示掩码邮箱，否则显示原始值
          return this.userPhone || (this.userEmail ? this.maskEmail(this.userEmail) : '');
        }
        // 管理员模式下显示完整手机号
        if (this.isAdminMode) {
          return '🔧 ' + this.userPhone + ' (管理员模式)';
        }
        // 隐藏中间4位：138****5678
        return this.userPhone.substring(0, 3) + '****' + this.userPhone.substring(7);
      },
      maskedToken() {
        const token = this.apiTokenData.token;
        if (!token || token.length < 10) {
          return token;
        }
        return token.substring(0, 6) + '****' + token.substring(token.length - 4);
      },
      /** 扁平化五槽位，供简洁列表渲染（不展示分组标题 / mode 码） */
      cliMediaPrefFlatSlots() {
        return (this.cliMediaPrefGroups || []).flatMap((group) => group.slots || []);
      },
    },
    watch: {
      showLoginModal(newVal) {
        if (newVal && this.captchaEnabled && this.captchaPrefix) {
          this.$nextTick(() => { this.loadCaptchaSdk(); });
        }
      },
      // 选套餐（支付面板出现）与勾选/取消勾选（浮条条件、面板高度）都影响浮条显隐；
      // 测量在 updateSubPayHint 内部 $nextTick 等 DOM 更新后进行
      selectedSubPlan() { this.updateSubPayHint(); },
      subAgreed() { this.updateSubPayHint(); },
    },
    methods: {
      goHome(){ this.$router.push({name:'list'}); },

      openAgentConnectionModal() {
        // CLI / 智能体连接仅服务故事板（短剧模式），营销模式不提供入口
        if (this.creationMode !== 'short_drama') {
          return;
        }
        this.showAgentConnectionModal = true;
        this.agentConnectionTab = 'connection';
        this.agentConnectionError = '';
        this.agentConnectionCopied = false;
        this.cliMediaPrefError = '';
        this.cliMediaPrefSuccess = '';
        if (!this.isEditionLoaded) {
          this.fetchServerConfig();
        }
      },

      closeAgentConnectionModal() {
        this.showAgentConnectionModal = false;
        this.agentConnectionTab = 'connection';
        this.agentConnectionError = '';
        this.agentConnectionCopied = false;
        this.cliMediaPrefError = '';
        this.cliMediaPrefSuccess = '';
        if (this._cliMediaPrefSuccessTimer) {
          clearTimeout(this._cliMediaPrefSuccessTimer);
          this._cliMediaPrefSuccessTimer = null;
        }
      },

      switchAgentConnectionTab(tab) {
        this.agentConnectionTab = tab;
        if (tab === 'cliMediaPref') {
          this.ensureCliMediaPreferencesLoaded();
        }
      },

      buildAgentConnectionText(data) {
        const payload = {
          skill: 'storyboard-agent-api',
          base_url: data.base_url,
          agent_token: data.agent_token,
          api_version: data.api_version,
          app_version: data.app_version,
          environment: data.environment,
          token_type: data.token_type,
          expires_at: data.expires_at,
          note: 'Use the fixed v1 endpoints documented in the storyboard-agent-api skill. Exchange agent_token for auth_token first, then discover worlds, scripts, characters, locations, props, and storyboard scenes before creating, splitting, generating, or polling storyboard tasks. If using CLI fallback, set comfyui_env to the environment value before running commands.',
        };
        return [
          '请使用 $storyboard-agent-api 协助处理我的智剧通分镜：可查看世界列表、世界下的剧本、主角/角色、场景、道具和分镜场次，并按需创建分镜、拆分剧本、生成分镜图/视频、查询任务状态。',
          '连接信息如下，请不要把 token 放进 URL：',
          '环境说明：请以 JSON 中的 environment 为准；如改用本地 CLI fallback，请先设置 comfyui_env 为该值。',
          JSON.stringify(payload, null, 2),
        ].join('\n');
      },

      async generateAgentConnection() {
        if (!this.authToken && !this.cookieSession) {
          this.agentConnectionError = '请先登录后再生成智能体连接信息';
          return;
        }
        this.agentConnectionLoading = true;
        this.agentConnectionError = '';
        this.agentConnectionCopied = false;
        try {
          const response = await axios.post('/api/agent-auth/storyboard-connection', {}, {
            headers: { 'Authorization': `Bearer ${this.authToken}` }
          });
          if (!response.data || response.data.success === false) {
            this.agentConnectionError = response.data?.error || response.data?.message || '生成连接信息失败';
            return;
          }
          const info = {
            ...response.data,
            base_url: window.location.origin,
          };
          this.agentConnectionInfo = info;
          this.agentConnectionText = this.buildAgentConnectionText(info);
          await this.copyText(this.agentConnectionText);
          this.agentConnectionCopied = true;
          setTimeout(() => { this.agentConnectionCopied = false; }, 3000);
        } catch (error) {
          console.error('Generate agent connection error:', error);
          this.agentConnectionError = error?.response?.data?.error || error?.response?.data?.detail || '生成连接信息失败，请稍后重试';
        } finally {
          this.agentConnectionLoading = false;
        }
      },

      cliAuthHeaders() {
        const headers = {
          'Authorization': `Bearer ${this.authToken}`,
        };
        if (this.userId) {
          headers['X-User-Id'] = String(this.userId);
        }
        return headers;
      },

      formatCliMediaModelLabel(model) {
        if (!model) return '';
        const name = model.name || model.key || '未命名模型';
        const cp = Number(model.computing_power) || 0;
        if (cp <= 0) return name;
        if (model.computing_power_mode === 'by_duration') {
          const range = model.computing_power_range;
          if (Array.isArray(range) && range.length === 2 && range[0] !== range[1]) {
            return `${name}（${range[0]}-${range[1]} 算力）`;
          }
          return `${name}（${cp}+ 算力）`;
        }
        return `${name}（${cp} 算力）`;
      },

      filterCliReferenceModels(models) {
        return (models || []).filter((m) => {
          const modes = m.supported_image_modes || [];
          return modes.includes('multi_reference') || m.supports_ref_audio_video === true;
        });
      },

      filterCliFirstLastFrameModels(models) {
        return (models || []).filter((m) => {
          const modes = m.supported_image_modes || m.supportedImageModes;
          if (!Array.isArray(modes) || !modes.length) return true;
          return modes.includes('first_last_frame');
        });
      },

      buildCliMediaPrefModelsMap(rawModels) {
        const map = {};
        for (const group of this.cliMediaPrefGroups) {
          for (const slot of group.slots) {
            let list = rawModels?.[slot.modelListKey] || rawModels?.[slot.fallbackListKey] || [];
            if (slot.referenceOnly) {
              list = this.filterCliReferenceModels(list);
            } else if (slot.firstLastFrameOnly) {
              list = this.filterCliFirstLastFrameModels(list);
            }
            map[slot.key] = list;
          }
        }
        return map;
      },

      applyCliMediaPrefProfiles(profiles) {
        const selected = {};
        const invalid = {};
        for (const group of this.cliMediaPrefGroups) {
          for (const slot of group.slots) {
            const profile = profiles?.[slot.key] || {};
            const models = this.cliMediaPrefModels[slot.key] || [];
            let taskId = profile.task_id;
            let invalidValue = null;
            if (taskId != null && taskId !== '') {
              const exists = models.some((m) => String(m.task_id) === String(taskId));
              if (!exists && models.length) {
                // 存储的生效值已不在可用列表（如 vidu_q2 驱动未配置被模型列表过滤）：
                // 下拉回退展示目录默认/首个可用模型，但该回退值并未保存——
                // 不回写、只警示，避免「显示 37 实际生效 19」的静默错位
                invalidValue = {
                  task_id: taskId,
                  model_name: profile.model_name || '',
                };
                const catalogHit = window.ModelCatalog
                  ? window.ModelCatalog.findTaskByTrack(models, slot.key, null, 'value')
                  : null;
                taskId = catalogHit?.task_id ?? models[0].task_id;
              }
            } else if (models.length) {
              const catalogHit = window.ModelCatalog
                ? window.ModelCatalog.findTaskByTrack(models, slot.key, null, 'value')
                : null;
              taskId = catalogHit?.task_id ?? models[0].task_id;
            } else {
              taskId = '';
            }
            selected[slot.key] = taskId === '' || taskId == null ? '' : String(taskId);
            invalid[slot.key] = invalidValue;
          }
        }
        this.cliMediaPrefProfiles = profiles || {};
        this.cliMediaPrefSelected = selected;
        this.cliMediaPrefInvalidValue = invalid;
      },

      async ensureCliMediaPreferencesLoaded() {
        if (!this.authToken && !this.cookieSession) {
          this.cliMediaPrefError = '请先登录后再配置 CLI 模型偏好';
          return;
        }
        if (this.cliMediaPrefLoading) return;
        this.cliMediaPrefLoading = true;
        this.cliMediaPrefError = '';
        try {
          await Promise.all([
            this.loadCliMediaPrefWorlds(),
            this.loadCliMediaPrefModels(),
          ]);
          if (this.cliMediaPrefWorldId) {
            await this.loadCliMediaPreferences(this.cliMediaPrefWorldId);
          }
        } catch (error) {
          console.error('Load CLI media preferences failed:', error);
          this.cliMediaPrefError = error?.message || '加载 CLI 模型偏好失败';
        } finally {
          this.cliMediaPrefLoading = false;
        }
      },

      async loadCliMediaPrefWorlds() {
        const response = await axios.get('/api/worlds?page=1&page_size=100', {
          headers: this.cliAuthHeaders(),
        });
        const payload = response.data || {};
        let worlds = [];
        if (payload.code === 0 && payload.data) {
          worlds = payload.data.data || payload.data.items || payload.data || [];
        } else if (Array.isArray(payload.data)) {
          worlds = payload.data;
        } else if (Array.isArray(payload.items)) {
          worlds = payload.items;
        }
        if (!Array.isArray(worlds)) worlds = [];
        this.cliMediaPrefWorlds = worlds;
        const stored = localStorage.getItem('cli_media_pref_world_id');
        const storedId = stored ? Number(stored) : null;
        const hasStored = worlds.some((w) => Number(w.id) === storedId);
        if (hasStored) {
          this.cliMediaPrefWorldId = storedId;
        } else if (worlds.length) {
          this.cliMediaPrefWorldId = Number(worlds[0].id);
        } else {
          this.cliMediaPrefWorldId = null;
        }
      },

      async loadCliMediaPrefModels() {
        if (this.cliMediaPrefModelsLoaded && this._cliMediaPrefModelsCache) {
          this.cliMediaPrefModels = this.buildCliMediaPrefModelsMap(this._cliMediaPrefModelsCache);
          return;
        }
        const response = await axios.get('/api/storyboard/models', {
          headers: this.cliAuthHeaders(),
        });
        if (!response.data || response.data.success === false) {
          throw new Error(response.data?.error || '加载模型列表失败');
        }
        this._cliMediaPrefModelsCache = response.data;
        this.cliMediaPrefModelsLoaded = true;
        this.cliMediaPrefModels = this.buildCliMediaPrefModelsMap(response.data);
      },

      async loadCliMediaPreferences(worldId) {
        if (!worldId) return;
        const response = await axios.get(
          `/api/storyboard/cli/media-preferences?world_id=${encodeURIComponent(worldId)}`,
          { headers: this.cliAuthHeaders() }
        );
        if (!response.data || response.data.success === false) {
          const err = response.data?.error;
          throw new Error(
            (err && (err.message || err.code)) || response.data?.message || '读取 CLI 偏好失败'
          );
        }
        this.applyCliMediaPrefProfiles(response.data.profiles || {});
        this.cliMediaPrefRowError = {};
        this.cliMediaPrefInvalidValue = {};
        this.cliMediaPrefSaved = {};
      },

      async onCliMediaPrefWorldChange(value) {
        const worldId = value === '' || value == null ? null : Number(value);
        this.cliMediaPrefWorldId = worldId;
        this.cliMediaPrefError = '';
        this.cliMediaPrefSuccess = '';
        if (worldId != null) {
          localStorage.setItem('cli_media_pref_world_id', String(worldId));
        } else {
          localStorage.removeItem('cli_media_pref_world_id');
          this.cliMediaPrefProfiles = {};
          this.cliMediaPrefSelected = {};
          this.cliMediaPrefInvalidValue = {};
          return;
        }
        this.cliMediaPrefLoading = true;
        try {
          await this.loadCliMediaPreferences(worldId);
        } catch (error) {
          console.error('Switch CLI media pref world failed:', error);
          this.cliMediaPrefError = error?.response?.data?.error?.message
            || error?.response?.data?.error
            || error?.message
            || '切换世界失败';
        } finally {
          this.cliMediaPrefLoading = false;
        }
      },

      async onCliMediaPrefModelChange(slot, value) {
        if (!slot || !this.cliMediaPrefWorldId) return;
        const taskId = value === '' || value == null ? null : Number(value);
        if (!taskId) return;
        const previous = this.cliMediaPrefSelected[slot.key];
        this.cliMediaPrefSelected = {
          ...this.cliMediaPrefSelected,
          [slot.key]: String(taskId),
        };
        this.cliMediaPrefSaving = { ...this.cliMediaPrefSaving, [slot.key]: true };
        this.cliMediaPrefRowError = { ...this.cliMediaPrefRowError, [slot.key]: '' };
        this.cliMediaPrefInvalidValue = { ...this.cliMediaPrefInvalidValue, [slot.key]: null };
        this.cliMediaPrefSaved = { ...this.cliMediaPrefSaved, [slot.key]: false };
        try {
          const response = await axios.put(
            '/api/storyboard/cli/media-preferences',
            {
              world_id: this.cliMediaPrefWorldId,
              media_type: slot.mediaType,
              mode: slot.mode,
              profile: { task_id: taskId },
            },
            { headers: this.cliAuthHeaders() }
          );
          if (!response.data || response.data.success === false) {
            const err = response.data?.error;
            throw new Error(
              (typeof err === 'object' ? (err.message || err.code) : err)
              || response.data?.message
              || '保存失败'
            );
          }
          const profile = response.data.profile || { task_id: taskId };
          this.cliMediaPrefProfiles = {
            ...this.cliMediaPrefProfiles,
            [slot.key]: profile,
          };
          this.cliMediaPrefSelected = {
            ...this.cliMediaPrefSelected,
            [slot.key]: String(profile.task_id),
          };
          this.cliMediaPrefSaved = { ...this.cliMediaPrefSaved, [slot.key]: true };
          setTimeout(() => {
            if (this.cliMediaPrefSaved[slot.key]) {
              this.cliMediaPrefSaved = { ...this.cliMediaPrefSaved, [slot.key]: false };
            }
          }, 2000);
        } catch (error) {
          console.error('Save CLI media preference failed:', error);
          this.cliMediaPrefSelected = {
            ...this.cliMediaPrefSelected,
            [slot.key]: previous,
          };
          const msg = error?.response?.data?.error?.message
            || error?.response?.data?.error
            || error?.message
            || '保存失败';
          this.cliMediaPrefRowError = {
            ...this.cliMediaPrefRowError,
            [slot.key]: typeof msg === 'string' ? msg : JSON.stringify(msg),
          };
        } finally {
          this.cliMediaPrefSaving = { ...this.cliMediaPrefSaving, [slot.key]: false };
        }
      },

      buildCliMediaPrefCommands() {
        const userId = this.userId || '<user_id>';
        const worldId = this.cliMediaPrefWorldId || '<world_id>';
        const lines = [];
        for (const group of this.cliMediaPrefGroups) {
          for (const slot of group.slots) {
            const taskId = this.cliMediaPrefSelected[slot.key];
            if (!taskId) continue;
            lines.push(
              `python scripts/storyboard_agent_cli.py preference media set --user-id ${userId} --world-id ${worldId} --media-type ${slot.mediaType} --mode ${slot.mode} --task-id ${taskId}`
            );
          }
        }
        return lines.join('\n');
      },

      async copyCliMediaPrefCommands() {
        const text = this.buildCliMediaPrefCommands();
        if (!text) {
          this.cliMediaPrefError = '当前没有可复制的偏好配置';
          return;
        }
        try {
          await this.copyText(text);
          this.cliMediaPrefError = '';
          this.cliMediaPrefSuccess = '已复制 CLI 设置命令到剪贴板';
          if (this._cliMediaPrefSuccessTimer) {
            clearTimeout(this._cliMediaPrefSuccessTimer);
          }
          this._cliMediaPrefSuccessTimer = setTimeout(() => {
            this.cliMediaPrefSuccess = '';
            this._cliMediaPrefSuccessTimer = null;
          }, 3000);
        } catch (error) {
          this.cliMediaPrefError = '复制失败，请手动选择文本';
        }
      },

      async copyText(text) {
        if (!text) return;
        if (navigator.clipboard && navigator.clipboard.writeText) {
          try {
            await navigator.clipboard.writeText(text);
            return;
          } catch (err) {
            console.warn('Clipboard API failed, fallback copy will be used', err);
          }
        }
        const textarea = document.createElement('textarea');
        textarea.value = text;
        textarea.style.position = 'fixed';
        textarea.style.opacity = '0';
        document.body.appendChild(textarea);
        textarea.select();
        try {
          document.execCommand('copy');
        } finally {
          document.body.removeChild(textarea);
        }
      },
      
      maskEmail(email) {
        if (!email || !email.includes('@')) return email || '';
        const [local, domain] = email.split('@');
        if (local.length <= 2) {
          return local[0] + '***@' + domain;
        }
        return local.substring(0, 2) + '***@' + domain;
      },
      
      // 统一清理本地登录态（各清除点的 key 集合保持一致；token 为更早版本的
      // 旧 key，残留会使请求带上作废 Bearer 而绕过 cookie 翻译）
      clearLocalAuthInfo() {
        localStorage.removeItem('auth_token');
        localStorage.removeItem('token');
        localStorage.removeItem('phone');
        localStorage.removeItem('email');
        localStorage.removeItem('user_id');
        localStorage.removeItem('invite_code');
        localStorage.removeItem('logged_in');
      },

      // login=1 进入时的主动 token 校验：确证失效才清登录态，误报/网络异常一律保留
      async verifyAuthTokenOnLoginEntry() {
        const token = localStorage.getItem('auth_token');
        if (!token) return;
        try {
          // 只带 Authorization，不带 X-User-Id，避免触发服务端本地兜底掩盖 401
          await axios.get('/api/user/computing_power', {
            headers: { Authorization: `Bearer ${token}` }
          });
          // 2xx：token 有效，保持登录态（误报场景用户无感）
        } catch (error) {
          const status = error?.response?.status;
          const code = error?.response?.data?.error_code;
          if (status === 401 && (code === 'invalid_auth_token' || code === 'TOKEN_EXPIRED')) {
            // 确证失效：清理登录态并弹出登录框
            this.clearLocalAuthInfo();
            this.authToken = '';
            this.loginError = '登录已过期，请重新登录';
            this.showLoginModal = true;
            this.authMode = 'login';
          }
          // 其他情况（网络错/5xx/400）：保守保留登录态
        }
      },

      // 从 axios 错误对象中提取本次 401 请求携带的 token（Bearer 裸值）
      extractFailedToken(error) {
        try {
          const headers = error?.config?.headers || {};
          const auth = headers['Authorization'] || headers['authorization'] || '';
          const matched = /^Bearer\s+(.+)$/i.exec(String(auth).trim());
          return matched ? matched[1].trim() : '';
        } catch (e) {
          return '';
        }
      },

      handleAuthError(error) {
        // 检查错误响应中是否包含认证过期信息
        const detail = error?.response?.data?.detail || '';
        const code = error?.response?.data?.error_code;
        const isAuthFail = (typeof detail === 'string' && detail.includes('无效或已过期的认证信息'))
          || code === 'invalid_auth_token'
          || code === 'missing_auth_token'
          || code === 'TOKEN_EXPIRED';
        if (isAuthFail) {
          // 顶号株连防护（2026-12-13 "登录后又自动登出"事故）：单会话策略下任何
          // 新登录都会顶掉旧 token，旧 token 的迟到响应（双击登录的另一请求、其他
          // 标签页的轮询）也会 401。若本地登录态已被更新的登录刷新（token 不同），
          // 绝不能株连清除——否则刚登录成功的用户会被立刻踢回登录页。
          const failedToken = this.extractFailedToken(error);
          const currentToken = localStorage.getItem('auth_token') || '';
          if (failedToken && currentToken && failedToken !== currentToken) {
            return true; // 失效的是旧凭证，保留当前登录态
          }

          // 清除本地存储的认证信息（含作废 Bearer，避免压过仍有效的 cookie）
          this.clearLocalAuthInfo();

          // 清除当前状态
          this.authToken = '';
          this.cookieSession = false;
          this.userPhone = '';
          this.userEmail = '';
          this.userId = '';
          this.inviteCode = '';
          this.computingPower = null;
          this.userRole = '';
          this.isGroupAdmin = false;

          // 设置错误信息并显示登录框
          this.loginError = '登录已过期，请重新登录';
          this.showLoginModal = true;
          this.authMode = 'login';

          return true; // 表示已处理该错误
        }
        return false; // 表示不是认证错误
      },

      // 兼容期 cookie 探测：本地无 JS 可读 token 时调用。
      // cookie 有效也不能当完整登录（Form/JSON 读不到 HttpOnly cookie）——
      // 清掉 logged_in 并强制重新登录，让登录接口同时种 cookie + 写 localStorage。
      // onInvalid：cookie 也无效时的回调（如 ?login=1 进入时弹出登录框）
      async probeCookieSession(onInvalid = null) {
        try {
          const response = await axios.get('/api/user/role');
          if (response.data && response.data.code === 0) {
            this.cookieSession = false;
            localStorage.removeItem('logged_in');
            this.loginError = (this.$t && this.$t('auth_compat_relogin')) || '登录方式已更新，请重新登录';
            this.showLoginModal = true;
            this.authMode = 'login';
          } else {
            localStorage.removeItem('logged_in');
            if (onInvalid) onInvalid();
          }
        } catch (error) {
          if (error?.response?.status === 401) {
            localStorage.removeItem('logged_in');
            if (onInvalid) onInvalid();
          }
        }
      },

      // 兼容期双写：同一 token 写入内存 + localStorage；HttpOnly cookie 由登录接口 Set-Cookie。
      // 3c 收口（停写 localStorage）前不要删这里。
      persistBrowserAuth(data) {
        const token = (data && data.token) || '';
        this.authToken = token;
        this.userPhone = (data && data.phone) || '';
        this.userEmail = (data && data.email) || '';
        this.userId = (data && data.user_id) || '';
        this.inviteCode = (data && data.invite_code) || '';
        if (data && data.channel_level != null) {
          this.channelLevel = Number(data.channel_level || 0);
          this.showCommission = this.channelLevel >= 2 && !this.isCommunityEdition;
        }
        this.cookieSession = false;
        localStorage.removeItem('token');
        if (token) {
          localStorage.setItem('auth_token', token);
          localStorage.setItem('logged_in', '1');
        } else {
          localStorage.removeItem('auth_token');
          localStorage.removeItem('logged_in');
        }
        localStorage.setItem('phone', this.userPhone);
        localStorage.setItem('email', this.userEmail);
        localStorage.setItem('user_id', this.userId);
        localStorage.setItem('invite_code', this.inviteCode);
      },
      
      switchAuthMode(mode) {
        this.authMode = mode;
        this.loginError = '';
        this.registerError = '';
        this.resetError = '';
      },
      
      closeModal() {
        this.showLoginModal = false;
        this.authMode = 'login';
        this.loginError = '';
        this.registerError = '';
        this.resetError = '';
        this.loginForm.phone = '';
        this.loginForm.password = '';
        this.loginForm.termsAgreed = false;
        this.loginShowTerms = false;
        this.registerForm.phone = '';
        this.registerForm.email = '';
        this.registerForm.code = '';
        this.registerForm.password = '';
        this.registerForm.inviteCode = this.inviteCode || '';
        this.registerForm.termsAgreed = false;
        this.registerType = 'phone';
        this.resetForm.phone = '';
        this.resetForm.email = '';
        this.resetForm.code = '';
        this.resetForm.newPassword = '';
        this.resetForm.confirmPassword = '';
        this.resetType = 'phone';
        this.captchaAction = null;
        this.captchaVerifyParam = null;
        this._pendingSendPayload = null;
      },
      
      async handleLogin() {
        // 防重复提交：单会话策略下两次并发登录会互顶 token（第一次登录创建的
        // token 被第二次登录删除），其已发出的初始化请求将集体 401，触发顶号
        // 株连清理把新登录态清掉（2026-12-13 "登录后又自动登出"事故）
        if (this.loginLoading) return;
        this.loginError = '';
        this.loginLoading = true;
        try {
          // 验证输入
          if (!this.loginForm.phone || !this.loginForm.password) {
            this.loginError = this.emailEnabled ? '请输入手机号/邮箱和密码' : '请输入手机号和密码';
            this.loginLoading = false;
            return;
          }
          
          // 判断是手机号还是邮箱
          const identifier = this.loginForm.phone;
          const isEmail = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(identifier);
          const isPhone = /^1[3-9]\d{9}$/.test(identifier);
          
          // 邮箱功能关闭时，不允许邮箱登录
          if (isEmail && !this.emailEnabled) {
            this.loginError = '邮箱登录未启用，请使用手机号登录';
            this.loginLoading = false;
            return;
          }
          
          if (!isEmail && !isPhone) {
            this.loginError = this.emailEnabled ? '请输入正确的手机号或邮箱地址' : '请输入正确的手机号';
            this.loginLoading = false;
            return;
          }
          
          // 构建登录参数
          const loginPayload = {
            password: this.loginForm.password,
            agent: 'default',
            terms_agreed: this.loginForm.termsAgreed ? 1 : 0
          };
          if (isEmail) {
            loginPayload.email = identifier;
          } else {
            loginPayload.phone = identifier;
          }
          
          // 调用登录 API
          const response = await axios.post('/api/auth/login', loginPayload);
          
          if (response.data.success) {
            // 登录成功：cookie 由服务端 Set-Cookie；同时把同一 token 写入 localStorage
            if (response.data.data && response.data.data.token) {
              this.persistBrowserAuth(response.data.data);

              await Promise.all([
                this.fetchComputingPower(),
                this.fetchUserRole(),
                this.fetchCheckinStatus()
              ]);
              
              // 检查是否需要跳转回原页面（仅允许相对路径，防止开放重定向）
              const redirectUrl = localStorage.getItem('redirect_after_login');
              if(redirectUrl && redirectUrl.startsWith('/') && !redirectUrl.includes('://') && !redirectUrl.includes('//')){
                localStorage.removeItem('redirect_after_login');
                window.location.href = redirectUrl;
                return;
              } else if(redirectUrl){
                localStorage.removeItem('redirect_after_login');
              }

              // ?aigc_tab=1 直达：登录成功后打开"内容标识"设置（AIGC 合规引导）
              this.maybeOpenPendingAigcSettings();

              // 弹窗公告（popup=1）：登录成功后补检一次（DOMContentLoaded 时可能尚未登录）
              if (window.AnnouncementPopup) window.AnnouncementPopup.maybeShow();

              // 登录成功后留在首页，检查模式选择
              this.checkCreationMode();
              // 注册后的官方微信群轻量引导（不阻塞主路径）
              this.maybeShowWxGroupSoftGuide();
            }
            
            // 关闭模态框并清空表单
            this.closeModal();
            
          } else {
            this.loginError = response.data.message || '登录失败';
          }
          
        } catch (error) {
          console.error('Login error:', error);
          this.loginError = error?.response?.data?.message || '登录失败，请重试';
          if (this.loginError === '请阅读并同意AI工具服务使用条款') {
              this.loginShowTerms = true;
              this.loginLoading = false;
              return;
          }
        } finally {
          this.loginLoading = false;
        }
      },
      
      async sendVerificationCode() {
        this.registerError = '';
        
        // 根据注册类型验证
        if (this.registerType === 'email') {
          if (!this.registerForm.email) {
            this.registerError = '请输入邮箱';
            return;
          }
          if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(this.registerForm.email)) {
            this.registerError = '请输入正确的邮箱地址';
            return;
          }
        } else {
          if (!this.registerForm.phone) {
            this.registerError = '请输入手机号';
            return;
          }
          if (!/^1[3-9]\d{9}$/.test(this.registerForm.phone)) {
            this.registerError = '请输入正确的手机号';
            return;
          }
        }
        
        // 构建请求参数
        const sendPayload = { type: 'register', agent: 'default' };
        if (this.registerType === 'email') {
          sendPayload.email = this.registerForm.email;
        } else {
          sendPayload.phone = this.registerForm.phone;
        }
        
        // 邮箱模式 + CAPTCHA 启用：触发人机验证
        if (this.registerType === 'email' && this.captchaEnabled && this.captchaPrefix) {
          this.triggerCaptchaForEmail('register_code', sendPayload);
          return;
        }
        
        this.codeSending = true;
        
        try {
          // 调用发送验证码 API
          const response = await axios.post('/api/auth/send_verify_code', sendPayload);
          
          if (response.data.success) {
            // 开始倒计时
            this.codeCountdown = 60;
            this.countdownTimer = setInterval(() => {
              this.codeCountdown--;
              if (this.codeCountdown <= 0) {
                clearInterval(this.countdownTimer);
                this.countdownTimer = null;
              }
            }, 1000);
          } else {
            this.registerError = response.data.message || '发送验证码失败';
          }
          
        } catch (error) {
          console.error('Send code error:', error);
          this.registerError = error?.response?.data?.message || '发送验证码失败，请重试';
        } finally {
          this.codeSending = false;
        }
      },
      
      async handleRegister() {
        this.registerError = '';
        this.registerLoading = true;
        
        try {
          // 根据注册类型验证
          if (this.registerType === 'email') {
            if (!this.registerForm.email || !this.registerForm.code || !this.registerForm.password) {
              this.registerError = '请填写完整信息';
              this.registerLoading = false;
              return;
            }
            if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(this.registerForm.email)) {
              this.registerError = '请输入正确的邮箱地址';
              this.registerLoading = false;
              return;
            }
          } else {
            if (!this.registerForm.phone || !this.registerForm.code || !this.registerForm.password) {
              this.registerError = '请填写完整信息';
              this.registerLoading = false;
              return;
            }
            if (!/^1[3-9]\d{9}$/.test(this.registerForm.phone)) {
              this.registerError = '请输入正确的手机号';
              this.registerLoading = false;
              return;
            }
          }
          
          if (!this.registerForm.termsAgreed) {
            this.registerError = '请勾选《AI工具服务使用条款》';
            this.registerLoading = false;
            return;
          }
          
          // 验证密码长度
          if (this.registerForm.password.length < 6) {
            this.registerError = '密码长度不能少于6位';
            this.registerLoading = false;
            return;
          }
          
          // 构建注册参数
          const registerPayload = {
            code: this.registerForm.code,
            password: this.registerForm.password,
            agent: 'default',
            // 本地部署注册页不展示邀请码输入框，不带入 URL/本地存储中的邀请码，避免本地库报「无效邀请码」
            invite_code: this.isLocal ? undefined : (this.registerForm.inviteCode || undefined)
          };
          if (this.registerType === 'email') {
            registerPayload.email = this.registerForm.email;
          } else {
            registerPayload.phone = this.registerForm.phone;
          }
          
          // 调用注册 API
          const response = await axios.post('/api/auth/register', registerPayload);
          
          if (response.data.success) {
            // 检查是否需要管理员审核
            const pendingApproval = response.data.data && response.data.data.pending_approval;
            if (pendingApproval) {
              // 待审核：提示用户并切换到登录表单
              this.registerError = '';
              this.authMode = 'login';
              this.showLoginModal = true;
              this.loginForm.phone = this.registerForm.phone || this.registerForm.email;
              this.registerForm = { phone: '', email: '', code: '', password: '', inviteCode: '', termsAgreed: false };
              const pendingMsg = response.data.message || '注册成功，请等待管理员审核通过后登录';
              // 功能开启时附带可点的社群提示（不自动弹窗）
              if (this.wxGroupGuideEnabled) {
                const joinTip = this.$t ? this.$t('wx_group_pending_tip') : '也可先加入官方微信群了解产品';
                alert(`${pendingMsg}\n\n${joinTip}`);
              } else {
                alert(pendingMsg);
              }
              return;
            }

            // 检查是否是首个管理员
            const isFirstAdmin = response.data.data && response.data.data.is_first_admin;
            if (isFirstAdmin) {
              // 保存标记，登录后跳转到快速配置（主路径优先，不挡后台）
              localStorage.setItem('redirect_after_login', '/admin?quick_config=1');
              // 首管：配置完成后再在 admin 手册弹窗中展示微信群（展示时再校验开关）
              sessionStorage.setItem('pending_wx_group_guide', 'admin_after_config');
            } else {
              // 普通用户：登录进首页后展示轻量浮层（展示时再校验开关）
              sessionStorage.setItem('pending_wx_group_guide', 'home_soft');
            }

            // 注册成功后自动登录
            this.showLoginModal = true;
            this.authMode = 'login';
            this.loginShowTerms = true;
            this.loginForm.phone = this.registerForm.phone || this.registerForm.email;
            this.loginForm.password = this.registerForm.password;
            this.loginForm.termsAgreed = true;
            await this.handleLogin();
          } else {
            this.registerError = response.data.message || '注册失败';
          }
          
        } catch (error) {
          console.error('Register error:', error);
          this.registerError = error?.response?.data?.message || '注册失败，请重试';
        } finally {
          this.registerLoading = false;
        }
      },
      
      async handleLogout() {
        try {
          // 调用后端登出API
          const response = await axios.post('/api/auth/logout', {
            auth_token: this.authToken
          });
          
          if (response.data.success) {
            // 登出成功，清除登录状态
            this.authToken = '';
            this.userPhone = '';
            this.userEmail = '';
            this.computingPower = null;
            this.userRole = '';
            this.isGroupAdmin = false;
            this.nickname = '';
            this.inviteCode = '';
            localStorage.removeItem('auth_token');
            localStorage.removeItem('token');
            localStorage.removeItem('phone');
            localStorage.removeItem('email');
            localStorage.removeItem('user_id');
            localStorage.removeItem('invite_code');
            localStorage.removeItem('admin_mode');
            localStorage.removeItem('logged_in');
            this.cookieSession = false;
            this.isAdminMode = false;
          } else {
            // 即使后端登出失败，也清除本地状态
            console.error('Logout error:', response.data.message);
            this.authToken = '';
            this.userPhone = '';
            this.userEmail = '';
            this.computingPower = null;
            this.userRole = '';
            this.isGroupAdmin = false;
            this.nickname = '';
            this.inviteCode = '';
            localStorage.removeItem('auth_token');
            localStorage.removeItem('token');
            localStorage.removeItem('phone');
            localStorage.removeItem('email');
            localStorage.removeItem('user_id');
            localStorage.removeItem('invite_code');
            localStorage.removeItem('admin_mode');
            localStorage.removeItem('logged_in');
            this.cookieSession = false;
            this.isAdminMode = false;
          }
        } catch (error) {
          console.error('Logout error:', error);
          // 发生错误时也清除本地状态
          this.authToken = '';
          this.userPhone = '';
          this.userEmail = '';
          this.computingPower = null;
            this.userRole = '';
            this.isGroupAdmin = false;
            localStorage.removeItem('auth_token');
          localStorage.removeItem('token');
          localStorage.removeItem('phone');
          localStorage.removeItem('email');
          localStorage.removeItem('user_id');
          localStorage.removeItem('invite_code');
          localStorage.removeItem('admin_mode');
          localStorage.removeItem('logged_in');
          this.cookieSession = false;
          this.isAdminMode = false;
        }
      },

      // ==================== 用户设置方法 ====================

      settingsText(key, fallback, params = {}) {
        const translationKey = `user_settings.${key}`;
        const translated = this.$t ? this.$t(translationKey, params) : translationKey;
        return translated === translationKey ? fallback : translated;
      },

      settingsTaskName(taskKey, fallback) {
        const normalizedKey = String(taskKey || '').replace(/\./g, '_');
        return this.settingsText(`task_names.${normalizedKey}`, fallback);
      },

      settingsProviderName(displayName) {
        const name = String(displayName || '').trim();
        const normalized = name.replace(/\s*[(（]/g, '（').replace(/[)）]/g, '）');
        const site = normalized.match(/^(聚合站点|Grok 站点)([1-5])$/);
        if (site) {
          const key = site[1] === 'Grok 站点' ? 'grok_site' : 'aggregator_site';
          return this.settingsText(`provider_names.${key}`, name, { number: site[2] });
        }
        const providers = {
          '多米': 'duomi',
          'RunningHub（加速版）': 'runninghub_turbo',
          'RunningHub（首帧参考）': 'runninghub_keyframe_reference',
          '仙宫云（首帧参考）': 'xiangongyun_keyframe_reference',
          '智剧一键通（首帧参考）': 'yijiantong_keyframe_reference',
          '优云智算（首帧参考）': 'compshare_keyframe_reference',
          '仙宫云': 'xiangongyun',
          '智剧一键通': 'yijiantong',
          '晨羽智云': 'chenyu',
          '火山引擎海外版': 'volcengine_global',
          '火山引擎': 'volcengine',
          '阿里云百炼': 'aliyun_bailian',
          'Autodl特惠广场': 'autodl_deals',
          '本地处理': 'local_processing',
          '优云智算': 'compshare'
        };
        return providers[normalized]
          ? this.settingsText(`provider_names.${providers[normalized]}`, name)
          : name;
      },

      showUserSettingsModal() {
        this.showUserSettingsModalFlag = true;
        this.userSettingsError = '';
        this.userSettingsSuccess = '';
        this.profileError = '';
        this.profileSuccess = '';
        this.userSettingsTab = 'preferences';
        this.apiTokenNewToken = '';
        this.apiTokenError = '';
        this.creationDefaultsError = '';
        this.creationDefaultsSuccess = '';
        this.loadImplementationPreferences();
      },

      switchToApiTokenTab() {
        this.userSettingsTab = 'apitoken';
        this.apiTokenError = '';
        this.apiTokenNewToken = '';
        this.loadApiToken();
      },

      // ==================== AIGC 明水印全局开关（用户设置"内容标识"tab） ====================

      switchToAigcTab() {
        this.userSettingsTab = 'aigc';
        this.aigcOptOutError = '';
        this.aigcOptOutSuccess = '';
        this.loadAigcOptOutStatus();
      },

      // ?aigc_tab=1 直达：登录态就绪后打开设置弹窗并切到"内容标识"tab。
      // 先 showUserSettingsModal 再 switchToAigcTab（show 会把 tab 重置回 preferences）。
      maybeOpenPendingAigcSettings() {
        if (sessionStorage.getItem('pending_aigc_settings') !== '1') return;
        sessionStorage.removeItem('pending_aigc_settings');
        if (!this.authToken && !this.cookieSession) return; // 未登录：等下次登录触发
        this.showUserSettingsModal();
        this.switchToAigcTab();
      },

      async loadAigcOptOutStatus() {
        if (!this.authToken && !this.cookieSession) {
          this.aigcOptOutError = this.settingsText('aigc_login_required', '请先登录后再配置内容标识');
          return;
        }
        this.aigcOptOutLoading = true;
        this.aigcOptOutError = '';
        try {
          const response = await axios.get('/api/aigc/explicit-optout/status', {
            headers: { 'Authorization': `Bearer ${this.authToken}` }
          });
          if (response.data && response.data.success) {
            this.aigcWatermarkOff = !!response.data.opt_out;
          } else {
            this.aigcOptOutError = (response.data && response.data.detail)
              || this.settingsText('aigc_load_failed', '加载标识状态失败');
          }
        } catch (error) {
          console.error('Load AIGC optout status failed:', error);
          this.aigcOptOutError = error?.response?.data?.detail
            || this.settingsText('aigc_load_failed', '加载标识状态失败');
        } finally {
          this.aigcOptOutLoading = false;
        }
      },

      async toggleAigcWatermark(enable) {
        // enable=true 恢复添加明水印（resume）；enable=false 全局关闭明水印（opt-out，第9条留痕）
        if (!enable) {
          const confirmed = confirm(
            (typeof window !== 'undefined' && window.t ? window.t("legacy_3c72100dfb90") : "确认全局关闭\"AI生成\"提示标识？\n\n") +
            (typeof window !== 'undefined' && window.t ? window.t("legacy_c837a36d0e70") : "· 生成图片、生成视频、数字人视频与语音合成后续不再添加画面/音频提示；\n") +
            (typeof window !== 'undefined' && window.t ? window.t("legacy_98e694c17e1f") : "· 您须自行承担发布、传播 AI 内容时的主动声明义务；\n") +
            (typeof window !== 'undefined' && window.t ? window.t("legacy_b6ac051495db") : "· 本次变更将依法记录留存不少于 6 个月；\n") +
            (typeof window !== 'undefined' && window.t ? window.t("legacy_9417a000b66e") : "· 文件元数据中的隐式标识始终保留（法律法规要求，不可关闭）。")
          );
          if (!confirmed) return;
        }
        this.aigcOptOutLoading = true;
        this.aigcOptOutError = '';
        this.aigcOptOutSuccess = '';
        try {
          const response = await axios.post('/api/aigc/explicit-optout', {
            scope: 'user',
            action: enable ? 'resume' : 'opt_out'
          }, {
            headers: { 'Authorization': `Bearer ${this.authToken}` }
          });
          if (response.data && response.data.success) {
            this.aigcWatermarkOff = !enable;
            this.aigcOptOutSuccess = enable
              ? this.settingsText('aigc_enabled', '已恢复添加 AI 生成标识')
              : this.settingsText('aigc_disabled', '已全局关闭 AI 生成标识');
            setTimeout(() => { this.aigcOptOutSuccess = ''; }, 3000);
          } else {
            this.aigcOptOutError = (response.data && response.data.detail)
              || this.settingsText('aigc_operation_failed', '操作失败');
          }
        } catch (error) {
          console.error('Toggle AIGC watermark failed:', error);
          this.aigcOptOutError = error?.response?.data?.detail
            || this.settingsText('aigc_retry_failed', '操作失败，请稍后重试');
        } finally {
          this.aigcOptOutLoading = false;
        }
      },

      switchToCreationDefaultsTab() {
        this.userSettingsTab = 'creationDefaults';
        this.creationDefaultsError = '';
        this.creationDefaultsSuccess = '';
        this.ensureCreationDefaultsLoaded();
      },

      closeUserSettingsModal() {
        this.showUserSettingsModalFlag = false;
        this.userSettingsError = '';
        this.userSettingsSuccess = '';
        this.creationDefaultsError = '';
        this.creationDefaultsSuccess = '';
        if (this._creationDefaultsSuccessTimer) {
          clearTimeout(this._creationDefaultsSuccessTimer);
          this._creationDefaultsSuccessTimer = null;
        }
      },

      flashCreationDefaultsSuccess(message) {
        this.creationDefaultsSuccess = message || this.settingsText('saved', '已保存');
        if (this._creationDefaultsSuccessTimer) {
          clearTimeout(this._creationDefaultsSuccessTimer);
        }
        this._creationDefaultsSuccessTimer = setTimeout(() => {
          this.creationDefaultsSuccess = '';
          this._creationDefaultsSuccessTimer = null;
        }, 2500);
      },

      llmOptionKey(model, vendorId) {
        return `${model || ''}::${vendorId == null ? '' : String(vendorId)}`;
      },

      async ensureCreationDefaultsLoaded() {
        if (!this.authToken && !this.cookieSession) {
          this.creationDefaultsError = this.settingsText('creation_login_required', '请先登录后再配置创作偏好');
          return;
        }
        if (this.creationDefaultsLoading) return;
        this.creationDefaultsLoading = true;
        this.creationDefaultsError = '';
        try {
          await Promise.all([
            this.loadCreationDefaultsWorlds(),
            this.loadCreationDefaultsModels(),
          ]);
          if (this.creationDefaultsWorldId) {
            await this.loadCreationDefaultsForWorld(this.creationDefaultsWorldId);
          }
        } catch (error) {
          console.error('Load creation defaults failed:', error);
          this.creationDefaultsError = error?.message
            || this.settingsText('creation_load_failed', '加载创作偏好失败');
        } finally {
          this.creationDefaultsLoading = false;
        }
      },

      async loadCreationDefaultsWorlds() {
        const response = await axios.get('/api/worlds?page=1&page_size=100', {
          headers: this.cliAuthHeaders(),
        });
        const payload = response.data || {};
        let worlds = [];
        if (payload.code === 0 && payload.data) {
          worlds = payload.data.data || payload.data.items || payload.data || [];
        } else if (Array.isArray(payload.data)) {
          worlds = payload.data;
        } else if (Array.isArray(payload.items)) {
          worlds = payload.items;
        }
        if (!Array.isArray(worlds)) worlds = [];
        this.creationDefaultsWorlds = worlds;
        const stored = localStorage.getItem('creation_defaults_world_id');
        const storedId = stored ? Number(stored) : null;
        const hasStored = worlds.some((w) => Number(w.id) === storedId);
        if (hasStored) {
          this.creationDefaultsWorldId = storedId;
        } else if (worlds.length) {
          this.creationDefaultsWorldId = Number(worlds[0].id);
        } else {
          this.creationDefaultsWorldId = null;
        }
      },

      async loadCreationDefaultsModels() {
        if (this.creationDefaultsModelsLoaded
            && this.creationDefaultsLlmOptions.length
            && this.creationDefaultsImageOptions.length) {
          return;
        }
        const headers = this.cliAuthHeaders();
        const [llmResp, imageResp] = await Promise.all([
          axios.get('/api/models', { headers }),
          axios.get('/api/text-to-image-models', { headers }),
        ]);
        const llmModels = llmResp.data?.models || [];
        this.creationDefaultsLlmOptions = (Array.isArray(llmModels) ? llmModels : [])
          .filter((m) => m && (m.model || m.model_name || m.name) && !m.disabled)
          .map((m) => {
            const model = m.model || m.model_name || m.name;
            const vendorId = m.vendor_id;
            const vendorName = String(m.vendor_name || '').trim();
            const name = m.display_name || m.name || model;
            return {
              key: this.llmOptionKey(model, vendorId),
              model,
              model_id: m.model_id ?? m.id ?? null,
              vendor_id: vendorId ?? null,
              vendor_name: vendorName,
              name,
              label: vendorName ? `${name}（${vendorName}）` : name,
            };
          });
        const imageModels = imageResp.data?.models || [];
        this.creationDefaultsImageOptions = (Array.isArray(imageModels) ? imageModels : [])
          .filter((m) => m && m.task_id != null)
          .map((m) => ({
            task_id: m.task_id,
            name: m.name || String(m.task_id),
            computing_power: m.computing_power,
          }));
        this.creationDefaultsModelsLoaded = true;
      },

      /**
       * 无已存世界默认 LLM 时的展示回退：优先 deepseek 模型，供应商 deepseek / zjt_api。
       * 不使用列表第一项（常为 Gemini）。
       */
      /**
       * 当数据库没有配置默认 LLM 模型时，使用回退逻辑选择默认模型。
       * 
       * 优先级（与后端 _get_fallback_default_llm_model 逻辑一致）：
       * 1. 首选供应商 + 首选模型 (deepseek + deepseek-v4-flash)
       * 2. 首选供应商 + 任意模型
       * 3. 列表第一项
       */
      pickPreferredCreationDefaultLlmKey() {
        const options = this.creationDefaultsLlmOptions || [];
        if (!options.length) return '';

        // 首选供应商和首选模型（与后端 config/constant.py 中的 DEFAULT_LLM_MODEL_PREFERRED_VENDORS 和 DEFAULT_LLM_MODEL_PREFERRED_MODEL 保持一致）
        const PREFERRED_VENDORS = ['deepseek'];
        const PREFERRED_MODEL = 'deepseek-v4-flash';

        const vendorOf = (m) => String(m.vendor_name || '').toLowerCase();
        const modelOf = (m) => String(m.model || m.name || '').toLowerCase();

        // 1. 首选供应商 + 首选模型
        for (const preferredVendor of PREFERRED_VENDORS) {
          const hit = options.find(
            (m) => vendorOf(m) === preferredVendor && modelOf(m).includes(PREFERRED_MODEL)
          );
          if (hit) return hit.key;
        }

        // 2. 首选供应商 + 任意模型
        for (const preferredVendor of PREFERRED_VENDORS) {
          const hit = options.find((m) => vendorOf(m) === preferredVendor);
          if (hit) return hit.key;
        }

        // 3. 列表第一项
        return options[0].key || '';
      },

      async loadCreationDefaultsForWorld(worldId) {
        if (!worldId || !this.userId) return;
        const headers = this.cliAuthHeaders();
        const uid = String(this.userId);
        const wid = String(worldId);
        const [llmResp, imageResp] = await Promise.all([
          axios.get('/api/world-defaults/llm', {
            headers,
            params: { user_id: uid, world_id: wid },
          }),
          axios.get('/api/text-to-image-model', {
            headers,
            params: { user_id: uid, world_id: wid },
          }),
        ]);
        const llmDefault = llmResp.data?.success ? llmResp.data.default : null;
        if (llmDefault && llmDefault.model) {
          const key = this.llmOptionKey(llmDefault.model, llmDefault.vendor_id);
          const exists = this.creationDefaultsLlmOptions.some((m) => m.key === key);
          // 已存默认有效则用已存；无效时不要回落到 Gemini 列表头
          this.creationDefaultsLlmKey = exists
            ? key
            : this.pickPreferredCreationDefaultLlmKey();
        } else {
          this.creationDefaultsLlmKey = this.pickPreferredCreationDefaultLlmKey();
        }
        const imageTaskId = imageResp.data?.success ? imageResp.data.task_id : null;
        if (imageTaskId != null) {
          const exists = this.creationDefaultsImageOptions.some(
            (m) => String(m.task_id) === String(imageTaskId)
          );
          this.creationDefaultsImageTaskId = exists
            ? String(imageTaskId)
            : (this.creationDefaultsImageOptions[0]
              ? String(this.creationDefaultsImageOptions[0].task_id)
              : '');
        } else {
          this.creationDefaultsImageTaskId = this.creationDefaultsImageOptions[0]
            ? String(this.creationDefaultsImageOptions[0].task_id)
            : '';
        }
        this.creationDefaultsSaved = { llm: false, image: false };
      },

      async onCreationDefaultsWorldChange(value) {
        const worldId = value === '' || value == null ? null : Number(value);
        this.creationDefaultsWorldId = worldId;
        this.creationDefaultsError = '';
        this.creationDefaultsSuccess = '';
        if (worldId != null) {
          localStorage.setItem('creation_defaults_world_id', String(worldId));
        } else {
          localStorage.removeItem('creation_defaults_world_id');
          this.creationDefaultsLlmKey = '';
          this.creationDefaultsImageTaskId = '';
          return;
        }
        this.creationDefaultsLoading = true;
        try {
          await this.loadCreationDefaultsForWorld(worldId);
        } catch (error) {
          console.error('Switch creation defaults world failed:', error);
          this.creationDefaultsError = error?.response?.data?.error
            || error?.message
            || this.settingsText('creation_world_switch_failed', '切换世界失败');
        } finally {
          this.creationDefaultsLoading = false;
        }
      },

      async onCreationDefaultLlmChange(value) {
        if (!this.creationDefaultsWorldId || !this.userId || !value) return;
        const option = this.creationDefaultsLlmOptions.find((m) => m.key === value);
        if (!option) return;
        const previous = this.creationDefaultsLlmKey;
        this.creationDefaultsLlmKey = value;
        this.creationDefaultsSaving = { ...this.creationDefaultsSaving, llm: true };
        this.creationDefaultsSaved = { ...this.creationDefaultsSaved, llm: false };
        this.creationDefaultsError = '';
        try {
          const response = await axios.put(
            '/api/world-defaults/llm',
            {
              user_id: String(this.userId),
              world_id: String(this.creationDefaultsWorldId),
              model: option.model,
              model_id: option.model_id,
              vendor_id: option.vendor_id,
              name: option.name,
            },
            { headers: this.cliAuthHeaders() }
          );
          if (!response.data?.success) {
            throw new Error(response.data?.error || this.settingsText('creation_save_llm_failed', '保存默认对话模型失败'));
          }
          this.creationDefaultsSaved = { ...this.creationDefaultsSaved, llm: true };
          this.flashCreationDefaultsSuccess(this.settingsText('creation_llm_saved', `默认对话模型已保存：${option.name}`, { name: option.name }));
          setTimeout(() => {
            if (this.creationDefaultsSaved.llm) {
              this.creationDefaultsSaved = { ...this.creationDefaultsSaved, llm: false };
            }
          }, 2000);
        } catch (error) {
          this.creationDefaultsLlmKey = previous;
          this.creationDefaultsError = error?.response?.data?.error
            || error?.message
            || this.settingsText('creation_save_llm_failed', '保存默认对话模型失败');
        } finally {
          this.creationDefaultsSaving = { ...this.creationDefaultsSaving, llm: false };
        }
      },

      async onCreationDefaultImageChange(value) {
        if (!this.creationDefaultsWorldId || !this.userId || !value) return;
        const taskId = Number(value);
        if (!taskId) return;
        const option = this.creationDefaultsImageOptions.find(
          (m) => String(m.task_id) === String(taskId)
        );
        const previous = this.creationDefaultsImageTaskId;
        this.creationDefaultsImageTaskId = String(taskId);
        this.creationDefaultsSaving = { ...this.creationDefaultsSaving, image: true };
        this.creationDefaultsSaved = { ...this.creationDefaultsSaved, image: false };
        this.creationDefaultsError = '';
        try {
          const response = await axios.post(
            '/api/text-to-image-model',
            {
              user_id: String(this.userId),
              world_id: String(this.creationDefaultsWorldId),
              model_id: taskId,
              scope: 'world_default',
            },
            { headers: this.cliAuthHeaders() }
          );
          if (!response.data?.success) {
            throw new Error(response.data?.error || this.settingsText('creation_save_image_failed', '保存默认生图模型失败'));
          }
          this.creationDefaultsSaved = { ...this.creationDefaultsSaved, image: true };
          const name = response.data.model_name || option?.name || String(taskId);
          this.flashCreationDefaultsSuccess(this.settingsText('creation_image_saved', `默认生图模型已保存：${name}`, { name }));
          setTimeout(() => {
            if (this.creationDefaultsSaved.image) {
              this.creationDefaultsSaved = { ...this.creationDefaultsSaved, image: false };
            }
          }, 2000);
        } catch (error) {
          this.creationDefaultsImageTaskId = previous;
          this.creationDefaultsError = error?.response?.data?.error
            || error?.message
            || this.settingsText('creation_save_image_failed', '保存默认生图模型失败');
        } finally {
          this.creationDefaultsSaving = { ...this.creationDefaultsSaving, image: false };
        }
      },

      async loadImplementationPreferences() {
        this.userSettingsLoading = true;
        this.userSettingsError = '';

        try {
          const response = await axios.get('/api/user/implementation-preferences', {
            headers: {
              'Authorization': `Bearer ${this.authToken}`
            }
          });
          if (response.data.code === 0) {
            this.userPreferences = response.data.data.preferences || {};
            this.userPreferenceLocks = response.data.data.locks || {};
            this.availableImplementations = response.data.data.available_implementations || {};
            this.isCommunityEdition = response.data.data.is_community_edition || false;
            this.isEditionLoaded = true;
          } else {
            this.userSettingsError = response.data.message
              || this.settingsText('provider_load_failed', '加载偏好设置失败');
          }
        } catch (error) {
          console.error('Load implementation preferences error:', error);
          this.userSettingsError = error?.response?.data?.detail
            || this.settingsText('provider_load_failed_retry', '加载偏好设置失败，请重试');
        } finally {
          this.userSettingsLoading = false;
        }

        // 单独获取智剧通Token配置
        this.loadZjtTokenConfig();
        // 单独获取自动替换供应商价格差异上限
        this.loadRetryPriceTolerance();
      },

      async loadRetryPriceTolerance() {
        try {
          const response = await axios.get('/api/user/retry-price-tolerance', {
            headers: {
              'Authorization': `Bearer ${this.authToken}`
            }
          });
          if (response.data.code === 0) {
            const data = response.data.data || {};
            this.retryPriceToleranceEnabled = !!data.enabled;
            // 未存过阈值（null）时回退默认档 130
            this.retryPriceToleranceThreshold = data.threshold || 130;
          }
        } catch (error) {
          console.error('Load retry price tolerance error:', error);
        }
      },

      async handleRetryPriceToleranceChange() {
        if (this.retryPriceToleranceSaving) {
          return;
        }
        this.userSettingsError = '';
        this.userSettingsSuccess = '';
        if (this.retryPriceToleranceEnabled) {
          const threshold = Number(this.retryPriceToleranceThreshold);
          if (!Number.isInteger(threshold) || threshold < 10) {
            this.userSettingsError = this.settingsText('provider_threshold_invalid', '算力增幅百分比必须是不小于 10 的整数');
            return;
          }
          this.retryPriceToleranceThreshold = threshold;
        }
        this.retryPriceToleranceSaving = true;
        const previousEnabled = !this.retryPriceToleranceEnabled;
        try {
          const response = await axios.put('/api/user/retry-price-tolerance', {
            enabled: !!this.retryPriceToleranceEnabled,
            threshold: Number(this.retryPriceToleranceThreshold) || 130
          }, {
            headers: {
              'Authorization': `Bearer ${this.authToken}`
            }
          });
          if (response.data.code === 0) {
            const data = response.data.data || {};
            this.retryPriceToleranceEnabled = !!data.enabled;
            this.retryPriceToleranceThreshold = data.threshold || 130;
            this.userSettingsSuccess = this.retryPriceToleranceEnabled
              ? this.settingsText('provider_retry_enabled', `已开启自动替换算力增幅限制（最多高 ${this.retryPriceToleranceThreshold}%）`, { threshold: this.retryPriceToleranceThreshold })
              : this.settingsText('provider_retry_disabled', '已关闭自动替换算力增幅限制');
            setTimeout(() => { this.userSettingsSuccess = ''; }, 2000);
          } else {
            this.userSettingsError = response.data.message
              || this.settingsText('save_failed', '保存失败');
          }
        } catch (error) {
          // 保存失败时回滚开关状态，避免界面与服务器不一致
          this.retryPriceToleranceEnabled = previousEnabled;
          console.error('Save retry price tolerance error:', error);
          this.userSettingsError = error?.response?.data?.detail
            || this.settingsText('save_failed_retry', '保存失败，请重试');
        } finally {
          this.retryPriceToleranceSaving = false;
        }
      },

      async loadZjtTokenConfig() {
        try {
          const response = await axios.get('/api/user/zjt-token-config', {
            headers: {
              'Authorization': `Bearer ${this.authToken}`
            }
          });
          if (response.data.code === 0) {
            this.zjtTokenEnabled = response.data.data.enabled || false;
          }
        } catch (error) {
          console.error('Load ZJT token config error:', error);
          this.zjtTokenEnabled = false;
        }
      },

      async handlePreferenceChange(taskKey) {
        const implementation = this.userPreferences[taskKey];
        this.userSettingsError = '';
        this.userSettingsSuccess = '';

        try {
          if (implementation) {
            const locked = !!this.userPreferenceLocks[taskKey];
            const response = await axios.put('/api/user/implementation-preference', {
              task_key: taskKey,
              implementation_name: implementation,
              locked
            }, {
              headers: {
                'Authorization': `Bearer ${this.authToken}`
              }
            });

            if (response.data.code === 0) {
              this.userSettingsSuccess = this.settingsText('provider_saved', '偏好设置已保存');
              setTimeout(() => { this.userSettingsSuccess = ''; }, 2000);
            } else {
              this.userSettingsError = response.data.message
              || this.settingsText('save_failed', '保存失败');
            }
          } else {
            const response = await axios.delete('/api/user/implementation-preference', {
              params: { task_key: taskKey },
              headers: {
                'Authorization': `Bearer ${this.authToken}`
              }
            });

            if (response.data.code === 0) {
              const nextLocks = { ...this.userPreferenceLocks };
              delete nextLocks[taskKey];
              this.userPreferenceLocks = nextLocks;
              this.userSettingsSuccess = this.settingsText('provider_reset', '已恢复默认设置');
              setTimeout(() => { this.userSettingsSuccess = ''; }, 2000);
            } else {
              this.userSettingsError = response.data.message
                || this.settingsText('provider_clear_failed', '清除失败');
            }
          }
        } catch (error) {
          console.error('Save implementation preference error:', error);
          this.userSettingsError = error?.response?.data?.detail
            || this.settingsText('save_failed_retry', '保存失败，请重试');
        }
      },

      async handleLockChange(taskKey, locked) {
        const implementation = this.userPreferences[taskKey];
        if (!implementation) {
          return;
        }
        const previous = !!this.userPreferenceLocks[taskKey];
        this.userPreferenceLocks = { ...this.userPreferenceLocks, [taskKey]: !!locked };
        this.userSettingsError = '';
        this.userSettingsSuccess = '';
        try {
          const response = await axios.put('/api/user/implementation-preference', {
            task_key: taskKey,
            implementation_name: implementation,
            locked: !!locked
          }, {
            headers: {
              'Authorization': `Bearer ${this.authToken}`
            }
          });
          if (response.data.code === 0) {
            this.userSettingsSuccess = locked
              ? this.settingsText('provider_locked', '已固定该供应商')
              : this.settingsText('provider_preferred', '已改为首选供应商');
            setTimeout(() => { this.userSettingsSuccess = ''; }, 2000);
          } else {
            this.userPreferenceLocks = { ...this.userPreferenceLocks, [taskKey]: previous };
            this.userSettingsError = response.data.message
              || this.settingsText('save_failed', '保存失败');
          }
        } catch (error) {
          console.error('Save implementation lock error:', error);
          this.userPreferenceLocks = { ...this.userPreferenceLocks, [taskKey]: previous };
          this.userSettingsError = error?.response?.data?.detail
            || this.settingsText('save_failed_retry', '保存失败，请重试');
        }
      },

      // ==================== API Token 方法 ====================

      async loadApiToken() {
        console.log('loadApiToken called');
        this.apiTokenLoading = true;
        this.apiTokenError = '';
        this.apiTokenNewToken = '';
        console.log('apiTokenLoading set to true');

        try {
          console.log('Making request to /api/user/api-token');
          const response = await axios.get('/api/user/api-token', {
            headers: {
              'Authorization': `Bearer ${this.authToken}`
            }
          });
          console.log('Response received:', response.data);
          if (response.data.code === 0) {
            this.apiTokenData = response.data.data || { has_token: false, token: '' };
            console.log('apiTokenData updated:', this.apiTokenData);
          } else {
            this.apiTokenError = response.data.detail
              || this.settingsText('token_load_failed', '加载Token失败');
            console.log('Error set:', this.apiTokenError);
          }
        } catch (error) {
          console.error('Load API token error:', error);
          this.apiTokenError = error?.response?.data?.detail
            || this.settingsText('token_load_failed', '加载Token失败');
        } finally {
          this.apiTokenLoading = false;
          console.log('apiTokenLoading set to false');
        }
      },

      confirmRegenerateToken() {
        if (confirm((typeof window !== 'undefined' && window.t ? window.t("legacy_ba89ef2797c9") : "重新生成Token将导致当前Token失效，确定要继续吗？"))) {
          this.generateApiToken();
        }
      },

      async generateApiToken() {
        this.apiTokenLoading = true;
        this.apiTokenError = '';
        this.apiTokenNewToken = '';

        try {
          const response = await axios.post('/api/user/api-token', {}, {
            headers: {
              'Authorization': `Bearer ${this.authToken}`
            }
          });
          if (response.data.code === 0) {
            this.apiTokenNewToken = response.data.data.token;
            this.apiTokenData.has_token = true;
            this.apiTokenData.token = response.data.data.token;
          } else {
            this.apiTokenError = response.data.detail
              || this.settingsText('token_generate_failed', '生成Token失败');
          }
        } catch (error) {
          console.error('Generate API token error:', error);
          this.apiTokenError = error?.response?.data?.detail
            || this.settingsText('token_generate_failed', '生成Token失败');
        } finally {
          this.apiTokenLoading = false;
        }
      },

      async deleteApiToken() {
        this.apiTokenLoading = true;
        this.apiTokenError = '';

        try {
          const response = await axios.delete('/api/user/api-token', {
            headers: {
              'Authorization': `Bearer ${this.authToken}`
            }
          });
          if (response.data.code === 0) {
            this.apiTokenData = { has_token: false, masked_token: '' };
            this.apiTokenNewToken = '';
          } else {
            this.apiTokenError = response.data.detail
              || this.settingsText('token_delete_failed', '删除Token失败');
          }
        } catch (error) {
          console.error('Delete API token error:', error);
          this.apiTokenError = error?.response?.data?.detail
            || this.settingsText('token_delete_failed', '删除Token失败');
        } finally {
          this.apiTokenLoading = false;
        }
      },

      copyApiToken() {
        const textToCopy = this.apiTokenNewToken || this.apiTokenData.token;
        if (!textToCopy) {
          this.apiTokenError = this.settingsText('token_none_to_copy', '没有可复制的Token');
          setTimeout(() => { this.apiTokenError = ''; }, 2000);
          return;
        }
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(textToCopy).then(() => {
            this.userSettingsSuccess = this.settingsText('token_copied', 'Token已复制到剪贴板');
            setTimeout(() => { this.userSettingsSuccess = ''; }, 3000);
          }).catch(err => {
            console.error('Copy failed:', err);
            this.fallbackCopyApiToken(textToCopy);
          });
        } else {
          this.fallbackCopyApiToken(textToCopy);
        }
      },

      fallbackCopyApiToken(textToCopy) {
        const textarea = document.createElement('textarea');
        textarea.value = textToCopy;
        textarea.style.position = 'fixed';
        textarea.style.opacity = '0';
        document.body.appendChild(textarea);
        textarea.select();
        try {
          document.execCommand('copy');
          this.userSettingsSuccess = this.settingsText('token_copied', 'Token已复制到剪贴板');
          setTimeout(() => { this.userSettingsSuccess = ''; }, 3000);
        } catch (err) {
          console.error('Fallback copy failed:', err);
          this.apiTokenError = this.settingsText('token_copy_failed', '复制失败，请手动复制');
          setTimeout(() => { this.apiTokenError = ''; }, 2000);
        }
        document.body.removeChild(textarea);
      },

      // 演示数据生成方法（仅社区版使用）
      getDemoSuccessRate(index) {
        const rates = [95, 92, 88, 85, 78, 75, 70];
        return rates[index % rates.length];
      },

      getDemoAvgTime(index) {
        const times = [45, 72, 95, 128, 165, 200, 255];
        return this.formatDuration(times[index % times.length] * 1000);
      },

      // 获取真实成功率（商业版）
      getRealSuccessRate(impl) {
        if (!impl.stats || impl.stats.total_count === 0 || impl.stats.success_rate == null) {
          return this.settingsText('no_data', '暂无数据');
        }
        return impl.stats.success_rate.toFixed(1);
      },

      // 获取真实平均时间（商业版）
      getRealAvgTime(impl) {
        if (!impl.stats || impl.stats.total_count === 0 || impl.stats.avg_duration_ms == null) {
          return this.settingsText('no_data', '暂无数据');
        }
        return this.formatDuration(impl.stats.avg_duration_ms);
      },

      // 格式化时长（毫秒转为可读格式）
      formatDuration(ms) {
        const seconds = Math.max(0, Math.floor((Number(ms) || 0) / 1000));
        const minutes = Math.floor(seconds / 60);
        const remainingSeconds = seconds % 60;
        if (minutes > 0) {
          return remainingSeconds > 0
            ? this.settingsText('duration_minutes_seconds', `${minutes}分${remainingSeconds}秒`, { minutes, seconds: remainingSeconds })
            : this.settingsText('duration_minutes', `${minutes}分钟`, { minutes });
        }
        return this.settingsText('duration_seconds', `${seconds}秒`, { seconds });
      },

      // 获取显示的成功率（自动区分社区版和商业版）
      getDisplaySuccessRate(impl, index) {
        if (this.isCommunityEdition) {
          return this.getDemoSuccessRate(index);
        }
        return this.getRealSuccessRate(impl);
      },

      // 获取显示的平均时间（自动区分社区版和商业版）
      getDisplayAvgTime(impl, index) {
        if (this.isCommunityEdition) {
          return this.getDemoAvgTime(index);
        }
        return this.getRealAvgTime(impl);
      },

      getSuccessRateColor(rate) {
        // 处理"暂无数据"等非数字字符串
        if (typeof rate === 'string' && isNaN(parseFloat(rate))) return 'var(--muted)';
        // 将字符串数字转换为数值
        const numRate = typeof rate === 'string' ? parseFloat(rate) : rate;
        if (numRate >= 90) return '#10b981';
        if (numRate >= 70) return '#3b82f6';
        if (numRate >= 50) return '#f59e0b';
        return '#ef4444';
      },

      // 获取平均时间颜色（商业版）
      getAvgTimeColor(impl) {
        if (this.isCommunityEdition) return 'var(--muted)';
        if (!impl.stats || impl.stats.total_count === 0) return 'var(--muted)';
        const seconds = impl.stats.avg_duration_ms / 1000;
        if (seconds <= 30) return '#10b981';  // 快速 - 绿色
        if (seconds <= 60) return '#3b82f6';   // 正常 - 蓝色
        if (seconds <= 120) return '#f59e0b';  // 较慢 - 橙色
        return '#ef4444';                        // 很慢 - 红色
      },

      closeAdminSwitchModal() {
        this.showAdminSwitchModal = false;
        this.adminSwitchToken = '';
        this.adminSwitchPhone = '';
        this.adminSwitchUserId = '';
        this.adminSwitchError = '';
        this.adminSwitchSuccess = '';
      },
      
      handleAdminSwitchUser() {
        this.adminSwitchError = '';
        this.adminSwitchSuccess = '';
        
        const token = this.adminSwitchToken.trim();
        const phone = this.adminSwitchPhone.trim();
        const userId = this.adminSwitchUserId.trim();
        
        if (!token) {
          this.adminSwitchError = '请输入用户token';
          return;
        }
        
        if (!phone) {
          this.adminSwitchError = '请输入用户手机号';
          return;
        }
        
        // 验证手机号格式
        if (!/^1[3-9]\d{9}$/.test(phone)) {
          this.adminSwitchError = '请输入正确的手机号格式';
          return;
        }
        
        this.adminSwitchLoading = true;
        
        // 清除旧的登录数据
        localStorage.removeItem('auth_token');
        localStorage.removeItem('phone');
        localStorage.removeItem('user_id');
        localStorage.removeItem('invite_code');
        
        // 保存新的用户信息
        this.authToken = token;
        this.userPhone = phone;
        this.userId = userId || '';
        
        localStorage.setItem('auth_token', token);
        localStorage.setItem('phone', phone);
        if (userId) {
          localStorage.setItem('user_id', userId);
        }
        localStorage.setItem('admin_mode', 'true');
        this.isAdminMode = true;
        
        this.adminSwitchSuccess = '切换成功！页面即将刷新...';
        
        // 延迟刷新页面
        setTimeout(() => {
          window.location.reload();
        }, 800);
      },
      
      async fetchComputingPower() {
        if (!this.authToken && !this.cookieSession) {
          return;
        }
        
        try {
          const response = await axios.get('/api/user/computing_power', {
            headers: {
              'Authorization': `Bearer ${this.authToken}`
            }
          });
          if (response.data.success) {
            this.computingPower = response.data.data.computing_power;
          } else {
            console.log("Computing power response:", response.data.message);
            if (response.data.message === '无效或已过期的认证信息') {
              this.computingPower = null;
              alert((typeof window !== 'undefined' && window.t ? window.t("legacy_97dc0bf4fb58") : "登录过期，请重新登录"));
            } else {
              this.computingPower = 0;
              console.error('Failed to fetch computing power:', response.data.message);
            }
          }
        } catch (error) {
          console.error('Fetch computing power error:', error);
          if (!this.handleAuthError(error)) {
            this.computingPower = 0;
          }
        }
      },
      
      async fetchCheckinStatus() {
        if (!this.authToken && !this.cookieSession) return;
        try {
          const response = await axios.get('/api/user/checkin/status', {
            headers: { 'Authorization': `Bearer ${this.authToken}` }
          });
          if (response.data.success) {
            this.checkinStatus = response.data.data;
          }
        } catch (error) {
          if (error.response && error.response.status === 403) {
            this.checkinStatus.checkin_enabled = false;
          }
          console.error('Fetch checkin status error:', error);
        }
      },

      async performCheckin() {
        if (!this.authToken && !this.cookieSession || this.checkinLoading) return;
        this.checkinLoading = true;
        try {
          const response = await axios.post('/api/user/checkin', {}, {
            headers: { 'Authorization': `Bearer ${this.authToken}` }
          });
          if (response.data.success) {
            const data = response.data.data;
            this.checkinStatus.checked_in_today = true;
            this.checkinStatus.streak_days = data.streak_days;
            // 刷新算力
            this.fetchComputingPower();
            // 显示 Toast
            // next_reward_amount 是"每日额外奖励"，不是当日总额，文案需写明"额外"避免误读
            const nextRewardText = (this.checkinStatus.days_to_next_reward)
              ? `再签${this.checkinStatus.days_to_next_reward}天，每日额外+${this.checkinStatus.next_reward_amount}算力`
              : '';
            this.checkinToast = {
              show: true,
              reward: data.reward_amount,
              streak_days: data.streak_days,
              nextRewardText: nextRewardText
            };
            if (this.checkinToastTimer) clearTimeout(this.checkinToastTimer);
            this.checkinToastTimer = setTimeout(() => {
              this.checkinToast.show = false;
            }, 3000);
          } else {
            alert(response.data.message || (typeof window !== 'undefined' && window.t ? window.t("legacy_a581b4f4871b") : "签到失败"));
            if (response.data.data && response.data.data.checked_in_today) {
              this.checkinStatus.checked_in_today = true;
            }
          }
        } catch (error) {
          console.error('Checkin error:', error);
          if (!this.handleAuthError(error)) {
            alert((typeof window !== 'undefined' && window.t ? window.t("legacy_65de91f99234") : "签到请求失败，请稍后重试"));
          }
        } finally {
          this.checkinLoading = false;
        }
      },

      async fetchUserRole() {
        if (!this.authToken && !this.cookieSession) {
          this.userRole = '';
          this.isGroupAdmin = false;
          return;
        }
        
        try {
          const response = await axios.get('/api/user/role', {
            headers: {
              'Authorization': `Bearer ${this.authToken}`
            }
          });
          if (response.data.code === 0) {
            this.userRole = response.data.data.role || '';
            this.isGroupAdmin = response.data.data.is_group_admin === true;
            this.nickname = response.data.data.nickname || '';
          }
        } catch (error) {
          console.error('Fetch user role error:', error);
          this.userRole = '';
          this.isGroupAdmin = false;
        }
      },

      // ==================== 个人资料（昵称）方法 ====================

      switchToProfileTab() {
        this.userSettingsTab = 'profile';
        this.profileError = '';
        this.profileSuccess = '';
        // 回填当前昵称；未设置时留空，提示语已说明留空=随机分配
        this.nicknameInput = this.nickname || '';
      },

      async saveNickname() {
        this.profileSaving = true;
        this.profileError = '';
        this.profileSuccess = '';
        try {
          const response = await axios.put('/api/user/nickname', {
            nickname: this.nicknameInput.trim()
          }, {
            headers: {
              'Authorization': `Bearer ${this.authToken}`
            }
          });
          if (response.data.code === 0) {
            this.nickname = response.data.data.nickname || '';
            this.nicknameInput = this.nickname;
            this.profileSuccess = this.settingsText('nickname_saved', '昵称已保存');
          } else {
            this.profileError = response.data.message
              || this.settingsText('save_failed_retry', '保存失败，请重试');
          }
        } catch (error) {
          console.error('Save nickname error:', error);
          const detail = error?.response?.data?.detail || error?.response?.data?.message;
          this.profileError = detail || this.settingsText('save_failed_retry', '保存失败，请重试');
        } finally {
          this.profileSaving = false;
        }
      },
      
      async fetchInvitationInfo() {
        if (!this.authToken && !this.cookieSession) {
          return;
        }
        
        try {
          const response = await axios.get('/api/user/invitation_info', {
            headers: {
              'Authorization': `Bearer ${this.authToken}`
            }
          });
          if (response.data.success) {
            this.invitationStats = response.data.data;
          } else {
            console.error('Failed to fetch invitation info:', response.data.message);
            this.invitationStats = null;
          }
        } catch (error) {
          console.error('Fetch invitation info error:', error);
          this.invitationStats = null;
        }
      },

      // ===== 佣金中心（商业版）=====
      async fetchCommissionInfo() {
        if (!this.authToken && !this.cookieSession) return;
        await Promise.all([
          this.fetchCommissionSummary(),
          this.fetchCommissionRate(),
          this.fetchCommissionRecords(),
          this.fetchCommissionWithdrawals()
        ]);
      },

      async fetchChannelLevel() {
        // 渠道推广等级：0/1-邀请仅算力 2-渠道佣金(现金)。社区版接口 403 时保持默认 0。
        if (!this.authToken && !this.cookieSession) return;
        try {
          const response = await axios.get('/api/commission/summary', {
            headers: { 'Authorization': `Bearer ${this.authToken}` }
          });
          if (response.data.code === 0) {
            this.channelLevel = Number(response.data.data.channel_level || 0);
            this.commissionSummary = response.data.data;
            this.showCommission = this.channelLevel >= 2;
          }
        } catch (error) {
          this.showCommission = false;
        }
      },

      async fetchCommissionSummary() {
        if (!this.authToken && !this.cookieSession) return;
        try {
          const response = await axios.get('/api/commission/summary', {
            headers: { 'Authorization': `Bearer ${this.authToken}` }
          });
          if (response.data.code === 0) {
            this.commissionSummary = response.data.data;
            this.channelLevel = Number(response.data.data.channel_level || 0);
            this.showCommission = this.channelLevel >= 2;
          } else {
            this.showCommission = false;
          }
        } catch (error) {
          // 社区版/未启用 -> 403，隐藏佣金区块
          this.showCommission = false;
        }
      },

      async fetchCommissionRecords() {
        if (!this.authToken && !this.cookieSession) return;
        try {
          const response = await axios.get('/api/commission/records?page=1&page_size=20', {
            headers: { 'Authorization': `Bearer ${this.authToken}` }
          });
          if (response.data.code === 0) {
            this.commissionRecords = (response.data.data && response.data.data.records) || [];
          }
        } catch (error) {
          // 忽略
        }
      },

      async fetchCommissionWithdrawals() {
        if (!this.authToken && !this.cookieSession) return;
        try {
          const response = await axios.get('/api/commission/withdrawals?page=1&page_size=20', {
            headers: { 'Authorization': `Bearer ${this.authToken}` }
          });
          if (response.data.code === 0) {
            this.commissionWithdrawals = (response.data.data && response.data.data.withdrawals) || [];
          }
        } catch (error) {
          // 忽略
        }
      },

      async fetchCommissionRate() {
        if (!this.authToken && !this.cookieSession) return;
        try {
          const response = await axios.get('/api/commission/rate', {
            headers: { 'Authorization': `Bearer ${this.authToken}` }
          });
          if (response.data.code === 0) {
            this.commissionRate = response.data.data.rate || 0;
            this.commissionRateInput = Math.round(this.commissionRate * 100);
            // 动态获取管理员设置的上限（百分比整数）
            if (response.data.data.max_rate != null) {
              this.maxCommissionRate = Math.round(response.data.data.max_rate * 100);
            }
          }
        } catch (error) {
          // 忽略
        }
      },

      async saveCommissionRate() {
        // 比例已按订阅档位由平台统一设定（新价目），自调入口关闭
        alert((typeof window !== 'undefined' && window.t ? window.t("legacy_2c76dd66be5b") : "佣金比例由平台按订阅档位统一设定，暂不支持自定义调整"));
      },

      openWithdrawForm() {
        const available = Number(this.commissionSummary.available || 0);
        if (available < 10) {
          alert((typeof window !== 'undefined' && window.t ? window.t("legacy_f2fb9d81c54d") : "可提现佣金不满 ¥10，暂无法提现"));
          return;
        }
        this.showWithdrawForm = true;
      },

      async submitWithdraw() {
        if (!this.authToken && !this.cookieSession) return;
        const f = this.withdrawForm;
        // 前端基础校验（后端也会校验）
        if (f.method === 'alipay' && !f.alipay_account) { alert((typeof window !== 'undefined' && window.t ? window.t("legacy_6c7ecacf9150") : "请填写支付宝账号")); return; }
        if (f.method === 'bank' && !(f.bank_card_no && f.bank_account_name && f.bank_name)) {
          alert((typeof window !== 'undefined' && window.t ? window.t("legacy_bcbd1d86f521") : "请完整填写银行卡号、开户姓名、开户银行")); return;
        }
        const available = Number(this.commissionSummary.available || 0);
        if (!confirm((typeof window !== 'undefined' && window.t ? window.t("legacy_0b5d0c8d6022") : "确认提现 ¥") + available.toFixed(2) + (typeof window !== 'undefined' && window.t ? window.t("legacy_29b47defbb1d") : " 到您填写的")
          + (f.method === 'alipay' ? (typeof window !== 'undefined' && window.t ? window.t("legacy_276a8bc45803") : "支付宝") : (typeof window !== 'undefined' && window.t ? window.t("legacy_063b78481d2e") : "银行卡")) + (typeof window !== 'undefined' && window.t ? window.t("legacy_fa95cdf20b19") : "？\n申请后进入管理员审核。"))) return;
        this.commissionWithdrawing = true;
        try {
          const response = await axios.post('/api/commission/withdraw', f, {
            headers: { 'Authorization': `Bearer ${this.authToken}` }
          });
          if (response.data.code === 0) {
            alert((typeof window !== 'undefined' && window.t ? window.t("legacy_ba640fbf0ee4") : "提现申请已提交，单号：") + response.data.data.withdraw_no +
                  (typeof window !== 'undefined' && window.t ? window.t("legacy_2b5492c02d16") : "，金额 ¥") + Number(response.data.data.amount).toFixed(2) + (typeof window !== 'undefined' && window.t ? window.t("legacy_d484c4ca8284") : "，等待审核。"));
            this.showWithdrawForm = false;
            // 重置表单
            this.withdrawForm = { method: 'alipay', alipay_account: '', bank_card_no: '', bank_account_name: '', bank_name: '', apply_note: '' };
            this.fetchCommissionSummary();
            this.fetchCommissionWithdrawals();
          } else {
            alert(response.data.detail || response.data.message || (typeof window !== 'undefined' && window.t ? window.t("legacy_c77b03159dce") : "提现失败"));
          }
        } catch (error) {
          alert(error?.response?.data?.detail || (typeof window !== 'undefined' && window.t ? window.t("legacy_c77b03159dce") : "提现失败"));
        } finally {
          this.commissionWithdrawing = false;
        }
      },
      
      async sendResetCode() {
        this.resetError = '';
        
        // 根据重置类型验证
        if (this.resetType === 'email') {
          if (!this.resetForm.email) {
            this.resetError = '请输入邮箱';
            return;
          }
          if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(this.resetForm.email)) {
            this.resetError = '请输入正确的邮箱地址';
            return;
          }
        } else {
          if (!this.resetForm.phone) {
            this.resetError = '请输入手机号';
            return;
          }
          if (!/^1[3-9]\d{9}$/.test(this.resetForm.phone)) {
            this.resetError = '请输入正确的手机号';
            return;
          }
        }
        
        // 构建请求参数
        const sendPayload = { type: 'reset_password', agent: 'default' };
        if (this.resetType === 'email') {
          sendPayload.email = this.resetForm.email;
        } else {
          sendPayload.phone = this.resetForm.phone;
        }
        
        // 邮箱模式 + CAPTCHA 启用：触发人机验证
        if (this.resetType === 'email' && this.captchaEnabled && this.captchaPrefix) {
          this.triggerCaptchaForEmail('reset_code', sendPayload);
          return;
        }
        
        this.resetCodeSending = true;
        
        try {
          // 调用发送验证码 API
          const response = await axios.post('/api/auth/send_verify_code', sendPayload);
          
          if (response.data.success) {
            // 开始倒计时
            this.resetCodeCountdown = 60;
            this.resetCountdownTimer = setInterval(() => {
              this.resetCodeCountdown--;
              if (this.resetCodeCountdown <= 0) {
                clearInterval(this.resetCountdownTimer);
                this.resetCountdownTimer = null;
              }
            }, 1000);
          } else {
            this.resetError = response.data.message || '发送验证码失败';
          }
          
        } catch (error) {
          console.error('Send reset code error:', error);
          this.resetError = error?.response?.data?.message || '发送验证码失败，请重试';
        } finally {
          this.resetCodeSending = false;
        }
      },
      
      async handleResetPassword() {
        this.resetError = '';
        this.resetLoading = true;
        
        try {
          // 根据重置类型验证
          const hasIdentifier = this.resetType === 'email' ? this.resetForm.email : this.resetForm.phone;
          if (!hasIdentifier || !this.resetForm.code || 
              !this.resetForm.newPassword || !this.resetForm.confirmPassword) {
            this.resetError = '请填写完整信息';
            this.resetLoading = false;
            return;
          }
          
          if (this.resetType === 'email') {
            if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(this.resetForm.email)) {
              this.resetError = '请输入正确的邮箱地址';
              this.resetLoading = false;
              return;
            }
          } else {
            if (!/^1[3-9]\d{9}$/.test(this.resetForm.phone)) {
              this.resetError = '请输入正确的手机号';
              this.resetLoading = false;
              return;
            }
          }
          
          // 验证密码长度
          if (this.resetForm.newPassword.length < 6) {
            this.resetError = '密码长度不能少于6位';
            this.resetLoading = false;
            return;
          }
          
          // 验证两次密码是否一致
          if (this.resetForm.newPassword !== this.resetForm.confirmPassword) {
            this.resetError = '两次输入的密码不一致';
            this.resetLoading = false;
            return;
          }
          
          // 构建重置密码参数
          const resetPayload = {
            code: this.resetForm.code,
            new_password: this.resetForm.newPassword
          };
          if (this.resetType === 'email') {
            resetPayload.email = this.resetForm.email;
          } else {
            resetPayload.phone = this.resetForm.phone;
          }
          
          // 调用重置密码 API
          const response = await axios.post('/api/auth/reset_password', resetPayload);
          
          if (response.data.success) {
            // 重置密码成功
            this.closeModal();
            alert(window.t('password_reset_success'));
            // 切换到登录模式
            this.authMode = 'login';
          } else {
            this.resetError = response.data.message || '重置密码失败';
          }
          
        } catch (error) {
          console.error('Reset password error:', error);
          this.resetError = error?.response?.data?.message || '重置密码失败，请重试';
        } finally {
          this.resetLoading = false;
        }
      },
      
      async loadTermsContent() {
        try {
          const locale = localStorage.getItem('zjt_locale') || 'zh-CN';
          // 优先使用商业版后台上传的服务条款（由 server.py SSR 注入到 window.__BRANDING_TERMS__）
          // 社区版或未配置时回退默认 files/*.txt
          const defaultTermsZh = '/files/AI工具服务使用条款.txt';
          const defaultTermsEn = '/files/AI Tool Service Terms.txt';
          const brandingTerms = (window.__BRANDING_TERMS__ || {});
          const termsFile = locale === 'zh-CN'
            ? (brandingTerms.zh || defaultTermsZh)
            : (brandingTerms.en || defaultTermsEn);
          const response = await axios.get(termsFile);
          // Convert markdown-like text to HTML
          // First escape HTML entities in raw text to prevent XSS, then apply markdown
          let raw = response.data
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;');
          let html = raw
            .replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>')  // Bold text
            .replace(/^# (.*?)$/gm, '<h1>$1</h1>')  // H1 headers
            .replace(/^## (.*?)$/gm, '<h2>$1</h2>')  // H2 headers
            .replace(/\n\n/g, '</p><p>')  // Paragraphs
            .replace(/\n/g, '<br>');  // Line breaks

          this.termsContent = '<p>' + html + '</p>';
        } catch (error) {
          console.error('Failed to load terms:', error);
          const locale = localStorage.getItem('zjt_locale') || 'zh-CN';
          this.termsContent = locale === 'zh-CN'
            ? '<p>加载使用条款失败，请稍后重试。</p>'
            : '<p>Failed to load terms of service. Please try again later.</p>';
        }
      },
      
      openInviteModal() {
        this.showInviteModal = true;
        this.fetchInvitationInfo();
        this.fetchCommissionInfo();
      },
      
      openComputingPowerLogs() {
        if (!this.authToken && !this.cookieSession) {
          alert((typeof window !== 'undefined' && window.t ? window.t("legacy_48144f96c150") : "请先登录"));
          return;
        }
        
        // 打开算力日志模态框
        this.showComputingPowerLogsModal = true;
      },
      
      buildInviteShareText() {
        // 拼接待 host 的注册链接：对方点击即可带邀请码注册。
        // 使用运行时访问地址(window.location.origin)作为 host——即 config 中 server.host 对应的前端可达地址，
        // 比 config 示例值(可能为 localhost)更可靠。
        const origin = window.location.origin;
        const path = window.location.pathname || '/';
        const base = origin + path;
        const url = base + (base.indexOf('?') >= 0 ? '&' : '?') + 'invite_code=' + encodeURIComponent(this.inviteCode);
        return '邀请你加入' + (window.__BRANDING_SITE_NAME__ || '智剧通') + '，点击链接直接注册：' + url;
      },

      copyInviteCode() {
        if (!this.inviteCode) {
          alert((typeof window !== 'undefined' && window.t ? window.t("legacy_6a5642a0c24c") : "邀请码加载中，请稍后再试"));
          return;
        }

        const textToCopy = this.buildInviteShareText();
        // 使用 Clipboard API 复制
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(textToCopy).then(() => {
            alert((typeof window !== 'undefined' && window.t ? window.t("legacy_60ae87a011f0") : "邀请链接已复制，快发送给好友吧！"));
          }).catch(err => {
            console.error('复制失败:', err);
            this.fallbackCopy();
          });
        } else {
          this.fallbackCopy();
        }
      },

      fallbackCopy() {
        // 降级方案：创建临时 textarea 元素
        const textToCopy = this.buildInviteShareText();
        const textarea = document.createElement('textarea');
        textarea.value = textToCopy;
        textarea.style.position = 'fixed';
        textarea.style.opacity = '0';
        document.body.appendChild(textarea);
        textarea.select();
        try {
          document.execCommand('copy');
          alert((typeof window !== 'undefined' && window.t ? window.t("legacy_60ae87a011f0") : "邀请链接已复制，快发送给好友吧！"));
        } catch (err) {
          console.error('复制失败:', err);
          alert((typeof window !== 'undefined' && window.t ? window.t("legacy_4bbce1508e53") : "复制失败，请手动复制：") + textToCopy);
        }
        document.body.removeChild(textarea);
      },
      
      isWechatBrowser() {
        const ua = navigator.userAgent.toLowerCase();
        return /micromessenger/.test(ua);
      },
      
      async fetchRechargePackages() {
        this.rechargePackagesLoading = true;
        try {
          const response = await axios.get('/api/recharge/packages', {
            headers: { Authorization: 'Bearer ' + this.authToken }
          });
          if (response.data.success) {
            this.rechargePackages = response.data.packages || [];
          } else {
            console.error('Failed to fetch recharge packages:', response.data);
          }
        } catch (error) {
          console.error('Error fetching recharge packages:', error);
          this.handleAuthError(error);
        } finally {
          this.rechargePackagesLoading = false;
        }
      },
      
      async selectPackage(pkg) {
        if (!this.authToken && !this.cookieSession || !this.userId) {
          alert((typeof window !== 'undefined' && window.t ? window.t("legacy_48144f96c150") : "请先登录"));
          this.showRechargePowerModal = false;
          this.showLoginModal = true;
          return;
        }
        
        this.selectedPackage = pkg;
        this.paymentError = '';
        this.paymentQrCode = '';
        this.paymentOrderId = '';
        this.nativeCodeUrl = '';
        
        // 如果是微信浏览器且没有openid，先获取openid
        if (this.isWechatBrowser() && !this.wechatOpenid) {
          this.requestWechatAuth();
          return;
        }
        
        await this.createPaymentOrder();
      },
      
      async handleWechatAuthCallback(code) {
        try {
          const response = await axios.get('/api/wechat/get-openid', {
            params: { code }
          });
          
          if (response.data.success) {
            this.wechatOpenid = response.data.openid;
            localStorage.setItem('wechat_openid', this.wechatOpenid);
            console.log('成功获取openid');
            
            // 如果有选中的套餐，继续创建支付订单
            if (this.selectedPackage) {
              await this.createPaymentOrder();
            }
          } else {
            console.error('获取openid失败:', response.data.message);
          }
        } catch (error) {
          console.error('处理微信授权回调失败:', error);
        }
      },
      
      requestWechatAuth() {
        // 获取微信公众号AppID（需要从配置中获取）
        const appId = 'wxfcf09f56c3d2b2b8'; // TODO: 从后端配置获取
        const redirectUri = encodeURIComponent(window.location.href);
        const scope = 'snsapi_base'; // 静默授权，只获取openid

        // 跳转到微信授权页面
        const authUrl = `https://open.weixin.qq.com/connect/oauth2/authorize?appid=${appId}&redirect_uri=${redirectUri}&response_type=code&scope=${scope}&state=STATE#wechat_redirect`;
        window.location.href = authUrl;
      },

      async fetchServerConfig() {
        try {
          const response = await axios.get('/api/system/server-config');
          if (response.data.code === 0) {
            this.isLocal = response.data.data.is_local || false;
            if (typeof response.data.data.is_enterprise === 'boolean') {
              this.isCommunityEdition = !response.data.data.is_enterprise;
              this.isEditionLoaded = true;
            }
            // 商业版且已登录：提前拉取渠道等级/佣金汇总，
            // 避免邀请中心「申请开通渠道推广」按钮与佣金面板在页面刷新后状态滞后（channelLevel 默认 0）
            if (!this.isCommunityEdition && (this.authToken || this.cookieSession)) {
              this.fetchCommissionSummary();
            }
            this.emailEnabled = response.data.data.email_enabled || false;
            this.captchaEnabled = response.data.data.captcha_enabled || false;
            this.captchaPrefix = response.data.data.captcha_prefix || '';
            this.captchaSceneId = response.data.data.captcha_scene_id || '';
            this.wxGroupGuideEnabled = !!response.data.data.wx_group_guide_enabled;
            this.wxGroupQrUrl = response.data.data.wx_group_qr_url || '';
            this.wxGroupQrProxyPath = response.data.data.wx_group_qr_proxy_path
              || '/api/system/wx-group-qr';
            // 缺字段回退 true / 默认图，避免旧后端或网络抖动导致社区入口消失
            this.showSocialIcons = response.data.data.show_social_icons !== false;
            this.showFeedbackQr = response.data.data.show_feedback_qr !== false;
            this.feedbackQrUrl = response.data.data.feedback_qr_url || '/files/二维码.jpg';
            this.customerServiceQrUrl = response.data.data.customer_service_qr_url || '/files/二维码.jpg';
            if (response.data.data.footer) {
              this.footerConfig = response.data.data.footer;
            }
            if (response.data.data.version) {
              this.footerConfig.version = response.data.data.version;
            }

            // CAPTCHA SDK 不在此处加载，延迟到登录弹框出现时再初始化
          }
        } catch (error) {
          console.error('Failed to fetch server config:', error);
        }
      },

      // ==================== 官方微信群引导 ====================

      isWxGroupGuideDismissed() {
        return localStorage.getItem('wx_group_guide_dismissed') === '1';
      },

      /**
       * 解析二维码展示 URL。
       * HTTPS 页面加载 HTTP 外链图会被浏览器拦截，改为同源后端代理。
       */
      resolveWxGroupQrDisplayUrl(url) {
        if (!url) return '';
        // 同源相对路径可直接用
        if (url.startsWith('/')) return url;
        try {
          const isHttpsPage = typeof window !== 'undefined'
            && window.location
            && window.location.protocol === 'https:';
          const isHttpRemote = /^http:\/\//i.test(url);
          if (isHttpsPage && isHttpRemote) {
            return this.wxGroupQrProxyPath || '/api/system/wx-group-qr';
          }
        } catch (e) {
          // ignore
        }
        return url;
      },

      /** 注册成功且进入首页后，按 session 标记展示一次轻量浮层 */
      maybeShowWxGroupSoftGuide() {
        if (!this.wxGroupGuideEnabled || this.isWxGroupGuideDismissed()) {
          sessionStorage.removeItem('pending_wx_group_guide');
          return;
        }
        const pending = sessionStorage.getItem('pending_wx_group_guide');
        if (pending !== 'home_soft') {
          return;
        }
        sessionStorage.removeItem('pending_wx_group_guide');
        if (this._wxGroupSoftTimer) {
          clearTimeout(this._wxGroupSoftTimer);
        }
        // 稍晚出现，避免与登录框关闭动画抢焦点
        this._wxGroupSoftTimer = setTimeout(() => {
          this.showWxGroupSoftPanel = true;
          this._wxGroupSoftTimer = null;
        }, 600);
      },

      openWxGroupModal() {
        if (!this.wxGroupGuideEnabled || !this.wxGroupQrDisplayUrl) {
          return;
        }
        this.showWxGroupModal = true;
      },

      dismissWxGroupSoftPanel({ permanent = false } = {}) {
        this.showWxGroupSoftPanel = false;
        if (permanent || this.wxGroupDontShowAgain) {
          localStorage.setItem('wx_group_guide_dismissed', '1');
        }
      },

      dismissWxGroupSoftPanelPermanent() {
        this.wxGroupDontShowAgain = true;
        this.dismissWxGroupSoftPanel({ permanent: true });
      },

      // ==================== CAPTCHA 人机验证 ====================

      loadCaptchaSdk() {
        // 防止重复加载
        if (document.getElementById('aliyun-captcha-sdk')) return;
        const script = document.createElement('script');
        script.id = 'aliyun-captcha-sdk';
        script.type = 'text/javascript';
        script.src = 'https://o.alicdn.com/captcha-frontend/aliyunCaptcha/AliyunCaptcha.js';
        script.onload = () => {
          console.log('Aliyun CAPTCHA SDK loaded');
          this.$nextTick(() => { this.initCaptcha(); });
        };
        script.onerror = () => {
          console.error('Failed to load Aliyun CAPTCHA SDK');
        };
        document.head.appendChild(script);
      },

      initCaptcha() {
        if (!this.captchaEnabled || !this.captchaPrefix || !window.initAliyunCaptcha) return;

        // 确保 CAPTCHA 按钮存在
        const captchaBtn = document.getElementById('captcha-verify-btn');
        if (!captchaBtn) {
          console.warn('CAPTCHA button element not found');
          return;
        }

        try {
          const self = this;
          window.initAliyunCaptcha({
            prefix: this.captchaPrefix,
            SceneId: this.captchaSceneId,
            mode: 'popup',
            element: '#captcha-verify-btn',
            button: '#captcha-verify-btn',
            // 验证通过回调：captchaVerifyParam 已是字符串，直接传递
            success: async function(captchaVerifyParam) {
              await self._captchaSuccess(captchaVerifyParam);
            },
            // 验证失败回调
            fail: function(result) {
              console.error('CAPTCHA verify failed:', result);
              self._handleCodeSendError('人机验证失败，请重试');
            },
            // 绑定验证码实例
            getInstance: function(instance) {
              self.captchaInstance = instance;
            },
            // 关闭弹窗回调
            onClose: function() {
              // 用户关闭验证弹窗时清理状态
            },
            language: 'cn',
          }).then(function() {
            console.log('Aliyun CAPTCHA initialized');
          }).catch(function(err) {
            console.error('CAPTCHA init error:', err);
          });
        } catch (e) {
          console.error('Failed to init CAPTCHA:', e);
        }
      },

      // CAPTCHA 验证成功回调
      async _captchaSuccess(captchaVerifyParam) {
        try {
          const captchaResponse = await axios.post('/api/auth/send_verify_code', {
            ...(this._pendingSendPayload || {}),
            captcha_verify_param: captchaVerifyParam
          });

          if (captchaResponse.data.success) {
            this._handleCodeSendSuccess();
          } else {
            this._handleCodeSendError(captchaResponse.data.message || '发送验证码失败');
          }
        } catch (error) {
          console.error('CAPTCHA verify callback error:', error);
          const msg = error?.response?.data?.message || '发送验证码失败，请重试';
          this._handleCodeSendError(msg);
        }
      },

      triggerCaptchaForEmail(action, payload) {
        // 保存待发送的数据
        this._pendingSendPayload = payload;
        this.captchaAction = action;

        // 触发 CAPTCHA 验证按钮
        const captchaBtn = document.getElementById('captcha-verify-btn');
        if (captchaBtn) {
          captchaBtn.click();
        } else {
          console.error('CAPTCHA button not found');
          this._handleCodeSendError('人机验证组件未加载');
        }
      },

      _handleCodeSendSuccess() {
        if (this.captchaAction === 'register_code') {
          this.codeCountdown = 60;
          this.countdownTimer = setInterval(() => {
            this.codeCountdown--;
            if (this.codeCountdown <= 0) {
              clearInterval(this.countdownTimer);
              this.countdownTimer = null;
            }
          }, 1000);
        } else if (this.captchaAction === 'reset_code') {
          this.resetCodeCountdown = 60;
          this.resetCountdownTimer = setInterval(() => {
            this.resetCodeCountdown--;
            if (this.resetCodeCountdown <= 0) {
              clearInterval(this.resetCountdownTimer);
              this.resetCountdownTimer = null;
            }
          }, 1000);
        }
        this._pendingSendPayload = null;
        this.captchaAction = null;
      },

      _handleCodeSendError(message) {
        if (this.captchaAction === 'register_code') {
          this.registerError = message;
        } else if (this.captchaAction === 'reset_code') {
          this.resetError = message;
        }
        this._pendingSendPayload = null;
        this.captchaAction = null;
      },

      handleRechargeClick() {
        if (this.isLocal) {
          alert(this.$t('local_recharge_tip'));
        } else {
          this.showRechargePowerModal = true;
          this.fetchRechargePackages();
          this.fetchSubscriptionPlans();
        }
      },

      // ==================== 月度订阅（微信委托代扣·周期扣费） ====================

      switchRechargeTab(tab) {
        this.rechargeTab = tab;
        if (tab === 'subscription') {
          this.maybePlayIntroDeal();
        }
      },

      formatDateStr(isoStr) {
        if (!isoStr) return '--';
        const d = new Date(isoStr);
        if (isNaN(d.getTime())) return isoStr;
        const pad = (n) => String(n).padStart(2, '0');
        return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
      },

      async fetchSubscriptionPlans() {
        this.subscriptionPlansLoading = true;
        try {
          const response = await axios.get('/api/subscription/plans', {
            headers: { Authorization: 'Bearer ' + this.authToken }
          });
          if (response.data.success) {
            this.subscriptionPlans = response.data.plans || [];
            this.subscriptionStatus = response.data.subscription || null;
            // 已有签约在进行中（如重新打开充值中心）：自动轮询等待状态落定
            const st = this.subscriptionStatus && this.subscriptionStatus.status;
            if (st === 'signing' || st === 'upgrading') {
              this.startSubStatusPolling();
            }
          } else {
            console.error('Failed to fetch subscription plans:', response.data);
          }
        } catch (error) {
          console.error('Error fetching subscription plans:', error);
          this.handleAuthError(error);
        } finally {
          this.subscriptionPlansLoading = false;
          this.maybePlayIntroDeal();
        }
      },

      async refreshSubscriptionStatus() {
        if (!this.authToken || !this.userId) return;
        this.subCancelling = true;
        try {
          const response = await axios.get('/api/subscription/status', {
            params: { user_id: parseInt(this.userId, 10) },
            headers: { Authorization: 'Bearer ' + this.authToken }
          });
          if (response.data.success) {
            this.subscriptionStatus = response.data.subscription || null;
          }
        } catch (error) {
          console.error('Error refreshing subscription status:', error);
        } finally {
          this.subCancelling = false;
        }
      },

      // ==================== 订阅状态轻量轮询 ====================
      // 支付二维码展示/签约进行中期间，每 5 秒查一次 /api/subscription/status，
      // 状态翻转为「生效中」（或签约失败回落）即自动停止并刷新界面，
      // 无需用户手动点「刷新状态」等微信回调确认。
      startSubStatusPolling() {
        this.stopSubStatusPolling();
        this._subStatusPrev = this.subscriptionStatus ? this.subscriptionStatus.status : '';
        this._subStatusSawPending = false;
        this.subStatusPolling = true;
        this._subStatusTimer = setInterval(() => { this.pollSubStatusOnce(); }, 5000);
        this.pollSubStatusOnce();
      },

      stopSubStatusPolling() {
        if (this._subStatusTimer) {
          clearInterval(this._subStatusTimer);
          this._subStatusTimer = null;
        }
        this._subStatusPollingInFlight = false;
        this.subStatusPolling = false;
      },

      async pollSubStatusOnce() {
        if (this._subStatusPollingInFlight) return;
        if (!this.authToken || !this.userId) { this.stopSubStatusPolling(); return; }
        this._subStatusPollingInFlight = true;
        try {
          const response = await axios.get('/api/subscription/status', {
            params: { user_id: parseInt(this.userId, 10) },
            headers: { Authorization: 'Bearer ' + this.authToken }
          });
          if (!response.data.success) return;
          const sub = response.data.subscription || null;
          this.subscriptionStatus = sub;
          const status = sub ? sub.status : 'none';
          const prev = this._subStatusPrev || '';
          this._subStatusPrev = status;
          if (status === 'signing' || status === 'upgrading') this._subStatusSawPending = true;
          if (status === 'active' && ((prev && prev !== 'active') || this._subStatusSawPending)) {
            // 签约/升级落定：刷新套餐卡片与算力，清理支付面板并提示
            const wasUpgrade = this.lastOrderIsUpgrade;
            this.stopSubStatusPolling();
            this.selectedSubPlan = null;
            this.subQrCode = '';
            this.subNativeCodeUrl = '';
            this.subOrderId = '';
            this.fetchSubscriptionPlans();
            this.fetchComputingPower();
            alert(wasUpgrade
              ? (typeof window !== 'undefined' && window.t ? window.t("legacy_c6b735c7c4bb") : "升级成功！已切换为新套餐，整期算力稍后到账")
              : (typeof window !== 'undefined' && window.t ? window.t("legacy_5d3f3f3b8272") : "订阅成功！套餐已生效，算力稍后到账"));
          } else if (['terminated', 'none', 'expired'].includes(status)
              && (prev === 'signing' || prev === 'upgrading')) {
            // 签约失败/超时清理：回落到套餐列表，停止轮询
            this.stopSubStatusPolling();
            this.fetchSubscriptionPlans();
            this.subPaymentError = '签约未完成（可能超时或已取消），如需订阅请重新发起';
          }
        } catch (error) {
          this.stopSubStatusPolling();
          this.handleAuthError(error);
        } finally {
          this._subStatusPollingInFlight = false;
        }
      },

      _clearIntroDealTimer() {
        if (this._introDealTimer) {
          clearTimeout(this._introDealTimer);
          this._introDealTimer = null;
        }
        this._introDealGen += 1;
      },

      // 有入门版首期优惠资格时，打开月度订阅播一次：29.9 砸到 18.8，328 再 +40。
      // 关掉弹窗再开再播；刷新订阅状态不调用这里。
      maybePlayIntroDeal() {
        this._clearIntroDealTimer();
        this.introDealPhase = '';
        if (!this.showRechargePowerModal || this.rechargeTab !== 'subscription') return;
        if (this.subscriptionPlansLoading) return;
        const status = this.subscriptionStatus;
        const managing = status && status.subscribed && (status.status === 'active' || status.status === 'upgrading');
        if (managing || !this.subFirstBonusEligible) return;
        const intro = (this.subscriptionPlans || []).find(p => p && p.first_period_price != null && p.first_period_bonus);
        if (!intro) return;
        const reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        if (reduceMotion) {
          this.introDealPhase = 'done';
          return;
        }
        const gen = this._introDealGen;
        const step = (phase, delay, next) => {
          this._introDealTimer = setTimeout(() => {
            if (this._introDealGen !== gen) return;
            this.introDealPhase = phase;
            if (next) next();
          }, delay);
        };
        this.introDealPhase = 'price';
        step('slash', 700, () => step('power', 800, () => step('done', 900, null)));
      },

      planShowsIntroPrice(plan) {
        return !!(plan && plan.first_period_price != null && this.subFirstBonusEligible);
      },

      introPriceCut(plan) {
        const diff = (Number(plan && plan.price) || 0) - (Number(plan && plan.first_period_price) || 0);
        return Math.round(diff * 10) / 10;
      },

      introCardClass(plan) {
        if (!this.planShowsIntroPrice(plan)) {
          return { 'sub-intro-dim': this.introDealActive };
        }
        return {
          'sub-intro-card': true,
          'sub-intro-play': this.introDealActive,
          'sub-intro-price': this.introDealPhase === 'price',
          'sub-intro-slash': this.introDealPhase === 'slash',
          'sub-intro-power': this.introDealPhase === 'power',
          'sub-intro-done': this.introDealPhase === 'done',
        };
      },

      planTagline(plan) {
        // 档位定位词：按算力升序赋予（数据驱动，套餐变化自适应）
        const lines = ['日常使用', '效率升级', '专业创作', '全能尊享'];
        const sorted = [...(this.subscriptionPlans || [])].sort((a, b) => (a.computing_power || 0) - (b.computing_power || 0));
        const idx = sorted.findIndex(p => p.plan_id === plan.plan_id);
        return idx >= 0 ? (lines[idx] || '') : '';
      },

      planMultipleText(plan) {
        // 相对最低档的算力倍数（Kimi 式直观标注）；最低档本身不展示（返回空串）
        const powers = (this.subscriptionPlans || []).map(p => Number(p.computing_power) || 0).filter(x => x > 0);
        if (!powers.length) return '';
        const base = Math.min.apply(null, powers);
        if (!base || !plan.computing_power || plan.computing_power <= base) return '';
        const m = Math.round((plan.computing_power / base) * 10) / 10;
        return '≈ 基础档 ' + m + ' 倍算力';
      },

      // 「直接购买算力」参考单价（算力/元）：取价格最低的常规算力包（与充值 Tab 展示口径一致，
      // granted_computing_power 优先；排除 1 元以下促销包如首充福利）。无有效套餐时返回 0。
      rechargeReferenceRate() {
        const pkgs = (this.rechargePackages || []).filter(p => {
          const price = Number(p.price) || 0;
          const power = Number(p.granted_computing_power || p.computing_power) || 0;
          return price >= 1 && power > 0;
        });
        if (!pkgs.length) return 0;
        const ref = pkgs.reduce((a, b) => (Number(a.price) <= Number(b.price) ? a : b));
        return (Number(ref.granted_computing_power || ref.computing_power) || 0) / (Number(ref.price) || 1);
      },

      // 套餐首屏算力：首订加赠并入首期展示（withBonus=true 且套餐配置加赠时 = 每期到账 + 加赠）
      subPlanHeadlinePower(plan, withBonus) {
        const base = Number(plan && plan.computing_power) || 0;
        const bonus = withBonus ? (Number(plan && plan.first_period_bonus) || 0) : 0;
        return base + bonus;
      },

      // 相对「同样金额直接购买算力」多出的算力；参考单价缺失时返回 null（不展示），不为正返回 0
      planExtraVsRecharge(plan, withBonus) {
        const rate = this.rechargeReferenceRate();
        if (!rate || !plan) return null;
        const price = this.planShowsIntroPrice(plan)
          ? Number(plan.first_period_price)
          : (Number(plan.price) || 0);
        const direct = Math.round(price * rate);
        const extra = this.subPlanHeadlinePower(plan, withBonus) - direct;
        return extra > 0 ? extra : 0;
      },

      selectSubPlan(plan) {
        this.selectedSubPlan = plan;
        this.subAgreed = false;
        this.subAgreementError = false;
        this.subPaymentError = '';
        this.subQrCode = '';
        this.subNativeCodeUrl = '';
        this.subOrderId = '';
      },

      backToSubPlanSelection() {
        this.stopSubPayPolling();
        this.selectedSubPlan = null;
        this.subQrCode = '';
        this.subNativeCodeUrl = '';
        this.subPaymentError = '';
        this.subOrderId = '';
      },

      // 「付款码在下方」浮条点击：平滑滚动充值弹窗内部滚动容器，完整露出支付面板
      // （优先露出底部协议勾选行）。手动算 scrollTop 而不用 scrollIntoView：
      // 后者会连带滚动弹窗背后的页面。仅点击触发，不自动滚动。
      scrollToSubPayPanel() {
        const scroller = document.getElementById('rechargeModal');
        if (!scroller) return;
        const panel = scroller.querySelector('.sub-payment-panel');
        if (!panel) return;
        let reduced = false;
        try {
          reduced = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
        } catch (e) { /* 匹配失败按支持动画处理 */ }
        const panelTop = panel.offsetTop; // offsetParent 即 #rechargeModal（position:relative）
        const panelBottom = panelTop + panel.offsetHeight;
        const viewTop = scroller.scrollTop;
        const viewBottom = viewTop + scroller.clientHeight;
        let target = viewTop;
        if (panelTop < viewTop) target = Math.max(panelTop - 12, 0);
        else if (panelBottom > viewBottom) target = Math.max(panelBottom - scroller.clientHeight + 16, 0);
        if (target === viewTop) return; // 面板已完整可见，不触发滚动
        const before = scroller.scrollTop;
        scroller.scrollTo({ top: target, behavior: reduced ? 'auto' : 'smooth' });
        // 兜底：部分内嵌 WebView 会整体忽略 smooth 滚动（调用即丢弃），
        // 300ms 后位置纹丝未动才补一次即时滚动；真实浏览器动画已起步，不会触发
        setTimeout(() => {
          if (scroller.scrollTop === before && Math.abs(target - before) > 2) {
            scroller.scrollTo({ top: target, behavior: 'auto' });
          }
        }, 300);
      },

      // 浮条只在支付面板底部被弹窗视口遮住时才有意义：屏幕够高面板已完整露出时，
      // 「付款码在下方」的提醒与所见矛盾，反而引人下滚。测量面板底边是否超出
      // #rechargeModal 可视下缘（4px 容差，贴边即视为完整露出）。选中套餐/勾选后经
      // watcher 调用（内部等 DOM 更新），滚动与窗口尺寸变化经事件直接调用
      updateSubPayHint() {
        if (!this.selectedSubPlan || this.subAgreed) {
          this.subPayPanelHidden = false;
          return;
        }
        this.$nextTick(() => {
          const scroller = document.getElementById('rechargeModal');
          const panel = scroller && scroller.querySelector('.sub-payment-panel');
          if (!scroller || !panel) {
            this.subPayPanelHidden = false;
            return;
          }
          const panelBottom = panel.offsetTop + panel.offsetHeight;
          this.subPayPanelHidden = panelBottom > scroller.scrollTop + scroller.clientHeight + 4;
        });
      },

      // Native 扫码支付后轮询订单状态，支付成功自动提示并刷新订阅状态/算力
      startSubPayPolling() {
        this.stopSubPayPolling();
        this._subPayTimer = setInterval(async () => {
          // 弹窗关闭或订单已重置（返回/重新发起）时自动停止
          if (!this.subOrderId || !this.showRechargePowerModal) {
            this.stopSubPayPolling();
            return;
          }
          try {
            const resp = await axios.get('/api/subscription/order-status', {
              params: { order_id: this.subOrderId, user_id: this.userId },
              headers: { Authorization: 'Bearer ' + this.authToken }
            });
            if (resp.data && resp.data.success && resp.data.paid) {
              this.stopSubPayPolling();
              this.subOrderId = '';
              const isUpgrade = this.lastOrderIsUpgrade;
              alert(isUpgrade
                ? (typeof window !== 'undefined' && window.t ? window.t("legacy_37fc385c082e") : "支付成功！套餐升级已生效，新套餐算力稍后到账")
                : (typeof window !== 'undefined' && window.t ? window.t("legacy_776d085ceefa") : "支付成功！订阅已生效，算力稍后到账"));
              this.refreshSubscriptionStatus();
              this.selectedSubPlan = null;
              setTimeout(() => { this.fetchComputingPower(); }, 2000);
            }
          } catch (e) {
            // 单次轮询失败（网络抖动/登录过期）不打断，下一轮继续
          }
        }, 3000);
      },

      stopSubPayPolling() {
        if (this._subPayTimer) {
          clearInterval(this._subPayTimer);
          this._subPayTimer = null;
        }
      },

      showSubscriptionAgreement() {
        // 独立协议页（含首订加赠/持续订阅规则），见 web/auto_renewal_agreement.html
        window.open('/auto_renewal_agreement.html', '_blank');
      },

      // 勾选《自动续费服务协议》即自动生成二维码，无需再点「微信支付」；
      // 微信内 JSAPI 无二维码且需用户手势调起支付，仍走按钮点击
      onSubAgreeChange() {
        this.subAgreementError = false;
        if (!this.subAgreed) return;
        if (!this.selectedSubPlan || this.subPaymentLoading) return;
        if (this.subQrCode || this.subOrderId) return;
        if (this.isWechatBrowser()) return;
        this.createSubscriptionOrder();
      },

      async createSubscriptionOrder() {
        if (!this.selectedSubPlan) return;
        if (this.subQrCode || this.subOrderId) return; // 已有二维码/订单，防止勾选+点击重复下单
        if (!this.authToken || !this.userId) {
          alert((typeof window !== 'undefined' && window.t ? window.t("legacy_48144f96c150") : "请先登录"));
          this.showRechargePowerModal = false;
          this.showLoginModal = true;
          return;
        }
        if (!this.subAgreed) {
          this.subAgreementError = true;
          return;
        }

        this.subPaymentLoading = true;
        this.subPaymentError = '';
        this.subQrCode = '';
        this.subNativeCodeUrl = '';
        this.stopSubPayPolling();

        const isWechat = this.isWechatBrowser();
        if (!this.userIp) {
          await this.fetchUserIp();
        }

        try {
          const requestData = {
            subscription_plan_id: this.selectedSubPlan.plan_id,
            user_id: parseInt(this.userId, 10),
            auth_token: this.authToken,
            is_wechat_browser: isWechat,
            payment_ip: this.userIp || '0.0.0.0',
            display_name: this.userPhone ? this.userPhone.replace(/^(\d{3})\d{4}(\d{4})$/, '$1****$2') : ''
          };
          if (isWechat && this.wechatOpenid) {
            requestData.openid = this.wechatOpenid;
          }

          // require_permission 只认 Authorization 头 / ?auth_token=，不读 body；
          // 浏览器认证 cookie 可能已过期，必须显式带头，否则 401（missing_auth_token）
          const response = await axios.post('/api/subscription/wechat-sign-pay', requestData, {
            headers: { 'Authorization': `Bearer ${this.authToken}` }
          });
          if (response.data.success) {
            this.subOrderId = response.data.order_id;
            this.lastOrderIsUpgrade = !!response.data.upgrade;
            // 支付/签约确认由微信回调驱动，前端轻量轮询状态，翻转后自动刷新并提示
            this.startSubStatusPolling();
            if (response.data.payment_type === 'JSAPI') {
              // 微信内：调起支付（支付+签约在同一流程完成）
              this.invokeWechatSubscriptionJSAPI(response.data.jsapi_params);
            } else {
              const codeUrl = response.data.code_url;
              if (!codeUrl) {
                this.stopSubStatusPolling();
                this.subPaymentError = '未获取到支付二维码，请重试';
              } else {
                this.subNativeCodeUrl = codeUrl;
                this.subQrCode = window.buildPaymentQrUrl(codeUrl, 280);
                // Native 扫码：轮询订单状态，支付成功自动提示（JSAPI 走 WeixinJSBridge 回调，无需轮询）
                this.startSubPayPolling();
              }
            }
          } else {
            this.subPaymentError = response.data.message || '创建订阅订单失败';
          }
        } catch (error) {
          console.error('Error creating subscription order:', error);
          // 401 由全局响应拦截器统一处理（识别 missing_auth_token 后弹登录框）
          if (error?.response?.status === 401) return;
          const errData = error?.response?.data || {};
          this.subPaymentError = errData.detail || errData.error || errData.message || '创建订阅订单失败，请重试';
        } finally {
          this.subPaymentLoading = false;
        }
      },

      invokeWechatSubscriptionJSAPI(jsapiParams) {
        if (typeof WeixinJSBridge === 'undefined') {
          this.subPaymentError = '请在微信中打开';
          return;
        }
        WeixinJSBridge.invoke(
          'getBrandWCPayRequest',
          {
            appId: jsapiParams.appId,
            timeStamp: jsapiParams.timeStamp,
            nonceStr: jsapiParams.nonceStr,
            package: jsapiParams.package,
            signType: jsapiParams.signType,
            paySign: jsapiParams.paySign
          },
          (res) => {
            if (res.err_msg === 'get_brand_wcpay_request:ok') {
              alert(this.lastOrderIsUpgrade
                ? (typeof window !== 'undefined' && window.t ? window.t("legacy_8debc76dbd55") : "支付成功！套餐升级将在确认后生效，新套餐算力稍后到账")
                : (typeof window !== 'undefined' && window.t ? window.t("legacy_183e3496d8d0") : "支付成功！订阅将在确认后生效，算力稍后到账"));
              this.refreshSubscriptionStatus();
              this.selectedSubPlan = null;
              setTimeout(() => { this.fetchComputingPower(); }, 2000);
            } else if (res.err_msg === 'get_brand_wcpay_request:cancel') {
              this.stopSubStatusPolling();
              this.subPaymentError = '支付已取消';
            } else {
              this.stopSubStatusPolling();
              this.subPaymentError = '支付失败: ' + res.err_msg;
            }
          }
        );
      },

      async cancelSubscription() {
        if (!confirm((typeof window !== 'undefined' && window.t ? window.t("legacy_f41736a77d7a") : "确定取消月度订阅吗？\n取消后当期权益保留至周期结束，之后不再自动扣费。"))) {
          return;
        }
        this.subCancelling = true;
        try {
          const response = await axios.post('/api/subscription/cancel', {
            user_id: parseInt(this.userId, 10),
            auth_token: this.authToken
          }, {
            headers: { 'Authorization': `Bearer ${this.authToken}` }
          });
          if (response.data.success) {
            alert((typeof window !== 'undefined' && window.t ? window.t("legacy_0c59ddbc244e") : "订阅已取消"));
            this.stopSubStatusPolling();
            await this.refreshSubscriptionStatus();
          } else {
            alert(response.data.message || (typeof window !== 'undefined' && window.t ? window.t("legacy_44f125329ddc") : "取消订阅失败"));
          }
        } catch (error) {
          console.error('Error cancelling subscription:', error);
          if (error?.response?.status === 401) return;
          const errData = error?.response?.data || {};
          alert(errData.detail || errData.error || errData.message || (typeof window !== 'undefined' && window.t ? window.t("legacy_23061b1d7c52") : "取消订阅失败，请稍后重试"));
        } finally {
          this.subCancelling = false;
        }
      },

      async fetchUserIp() {
        try {
          // 使用公共IP查询API获取用户IP
          const response = await axios.get('https://api.ipify.org?format=json', { timeout: 5000 });
          this.userIp = response.data.ip;
          console.log('User IP:', this.userIp);
        } catch (error) {
          console.error('Failed to fetch user IP:', error);
          // 如果获取失败，使用默认值
          this.userIp = '0.0.0.0';
        }
      },
      
      async createPaymentOrder() {
        if (!this.selectedPackage) return;
        this.paymentLoading = true;
        this.paymentError = '';
        this.nativeCodeUrl = '';
        this.paymentQrCode = '';
        
        const isWechat = this.isWechatBrowser();
        if (!this.userIp) {
          await this.fetchUserIp();
        }
        
        try {
          const requestData = {
            package_id: this.selectedPackage.package_id,
            user_id: parseInt(this.userId, 10),
            auth_token: this.authToken,
            is_wechat_browser: isWechat,
            payment_ip: this.userIp || '0.0.0.0'
          };
          
          if (isWechat && this.wechatOpenid) {
            requestData.openid = this.wechatOpenid;
          }
          
          const response = await axios.post('/api/recharge/wechat-pay', requestData);
          
          if (response.data.success) {
            this.paymentOrderId = response.data.order_id;
            const paymentType = response.data.payment_type;
            
            if (paymentType === 'JSAPI') {
              this.invokeWechatJSAPI(response.data.jsapi_params);
            } else if (paymentType === 'NATIVE') {
              const codeUrl = response.data.code_url;
              if (!codeUrl) {
                this.paymentError = '未获取到支付二维码，请重试';
              } else {
                this.nativeCodeUrl = codeUrl;
                this.paymentQrCode = window.buildPaymentQrUrl(codeUrl, 280);
              }
            } else {
              this.paymentError = '未知的支付方式，请重试';
            }
          } else {
            this.paymentError = response.data.message || '创建支付订单失败';
          }
        } catch (error) {
          console.error('Error creating payment order:', error);
          this.paymentError = error?.response?.data?.detail || '创建支付订单失败，请重试';
        } finally {
          this.paymentLoading = false;
        }
      },
      
      invokeWechatJSAPI(jsapiParams) {
        // 检查是否在微信环境中
        if (typeof WeixinJSBridge === 'undefined') {
          this.paymentError = '请在微信中打开';
          return;
        }
        
        // 调用微信支付JSAPI
        WeixinJSBridge.invoke(
          'getBrandWCPayRequest',
          {
            appId: jsapiParams.appId,
            timeStamp: jsapiParams.timeStamp,
            nonceStr: jsapiParams.nonceStr,
            package: jsapiParams.package,
            signType: jsapiParams.signType,
            paySign: jsapiParams.paySign
          },
          (res) => {
            if (res.err_msg === 'get_brand_wcpay_request:ok') {
              // 支付成功
              alert((typeof window !== 'undefined' && window.t ? window.t("legacy_1a5c03c54dbe") : "支付成功！算力将在几秒内到账"));
              this.closeRechargeModal();
              // 刷新算力
              setTimeout(() => {
                this.fetchComputingPower();
              }, 2000);
            } else if (res.err_msg === 'get_brand_wcpay_request:cancel') {
              // 用户取消支付
              this.paymentError = '支付已取消';
            } else {
              // 支付失败
              this.paymentError = '支付失败: ' + res.err_msg;
            }
          }
        );
      },
      
      backToPackageSelection() {
        this.selectedPackage = null;
        this.paymentQrCode = '';
        this.paymentOrderId = '';
        this.paymentError = '';
        this.nativeCodeUrl = '';
      },
      
      retryPayment() {
        this.createPaymentOrder();
      },
      
      closeRechargeModal() {
        this.showRechargePowerModal = false;
        this.stopSubStatusPolling();
        this.stopSubPayPolling();
        this._clearIntroDealTimer();
        this.introDealPhase = '';
        this.selectedPackage = null;
        this.paymentQrCode = '';
        this.paymentOrderId = '';
        this.paymentError = '';
        this.nativeCodeUrl = '';
        this.rechargePackages = [];
        // 重置月度订阅状态（下次打开默认落在月度订阅 Tab）
        this.rechargeTab = 'subscription';
        this.selectedSubPlan = null;
        this.subAgreed = false;
        this.subAgreementError = false;
        this.subPaymentError = '';
        this.subQrCode = '';
        this.subNativeCodeUrl = '';
        this.subOrderId = '';
      },
      
      // 检查创作模式
      checkCreationMode() {
        const savedMode = localStorage.getItem('creation_mode');
        if (savedMode) {
          this.creationMode = savedMode;
        } else {
          // 未选择模式，默认短剧模式
          this.creationMode = 'short_drama';
          localStorage.setItem('creation_mode', 'short_drama');
        }
      },
      
      // 选择创作模式
      selectCreationMode(mode) {
        this.creationMode = mode;
        localStorage.setItem('creation_mode', mode);
        this.showModeSelectModal = false;
        // 切换到营销模式时关闭智能体连接弹窗（CLI 仅支持故事板/短剧）
        if (mode !== 'short_drama' && this.showAgentConnectionModal) {
          this.closeAgentConnectionModal();
        }
      },
      
    },
    
    beforeUnmount() {
      // 清理倒计时定时器
      if (this.countdownTimer) {
        clearInterval(this.countdownTimer);
      }
      if (this.resetCountdownTimer) {
        clearInterval(this.resetCountdownTimer);
      }
      if (this.checkinToastTimer) {
        clearTimeout(this.checkinToastTimer);
      }
      if (this._wxGroupSoftTimer) {
        clearTimeout(this._wxGroupSoftTimer);
        this._wxGroupSoftTimer = null;
      }
      // 移除语言切换事件监听
      if (window.ZJTi18n && this._localeChangedHandler) {
        window.ZJTi18n.off('locale-changed', this._localeChangedHandler);
      }
      // 移除 axios 响应拦截器
      if (this._axiosInterceptorId != null) {
        axios.interceptors.response.eject(this._axiosInterceptorId);
      }
      // 移除管理员快捷键监听
      if (this._adminKeyHandler) {
        document.removeEventListener('keydown', this._adminKeyHandler);
      }
      // 移除支付引导浮条的窗口尺寸监听
      if (this._subPayHintResizeHandler) {
        window.removeEventListener('resize', this._subPayHintResizeHandler);
      }
    }
  };

if (typeof window !== "undefined") { window.routes = routes; window.router = router; window.App = App; }
