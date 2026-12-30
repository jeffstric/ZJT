/**
 * 音色库选择器（Vue 3 组件，仅 index.html 声音页使用）
 *
 * - 卡片网格：音色名 + 人设描述 + 标签（性别/语言/风格）
 * - 筛选：全部 / 女声 / 男声 / 方言
 * - 试听：调服务端缓存接口（固定示例句，免费），前端内存去重防连点
 * - v-model：选中的 voice_id（null=未选）
 *
 * 数据渲染全部使用 {{ }} 插值（Vue 自动转义），音色文案来自后端运营配置，
 * 不做任何 v-html（前端安全红线，见 AGENTS.md X 系列）。
 */
(function (global) {
  'use strict';

  var LANGUAGE_LABELS = { zh: '中文', 'zh-dialect': '中文方言', en: 'English', ja: '日本語', ko: '한국어',
                          th: 'ไทย', vi: 'Tiếng Việt', id: 'Bahasa Indonesia', ms: 'Bahasa Melayu', tl: 'Filipino',
                          pt: 'Português', es: 'Español', fr: 'Français', de: 'Deutsch', it: 'Italiano',
                          ru: 'Русский', ar: 'العربية' };

  // 界面语言（右上角语言切换器）→ 音色语言筛选默认值
  function localeToVoiceLang(locale) {
    var l = String(locale || '').toLowerCase();
    if (l.indexOf('zh') === 0) return 'zh';
    if (l.indexOf('en') === 0) return 'en';
    var voiceLanguages = ['ja', 'ko', 'th', 'vi', 'id', 'ms', 'tl', 'pt', 'es', 'fr', 'de', 'it', 'ru', 'ar'];
    for (var i = 0; i < voiceLanguages.length; i++) {
      if (l.indexOf(voiceLanguages[i]) === 0) return voiceLanguages[i];
    }
    return 'all';
  }

  function currentLocaleVoiceLang() {
    try {
      if (global.ZJTi18n && global.ZJTi18n.getLocale) {
        return localeToVoiceLang(global.ZJTi18n.getLocale());
      }
    } catch (e) { /* i18n 未就绪时回退 localStorage */ }
    return localeToVoiceLang(global.localStorage && global.localStorage.getItem('zjt_locale'));
  }

  var VoicePicker = {
    name: 'VoicePicker',
    props: {
      modelValue: { type: Number, default: null },
      loading: { type: Boolean, default: false },
    },
    emits: ['update:modelValue', 'tiers-loaded'],
    data: function () {
      return {
        voices: [],
        powerTiers: [],
        maxTextLength: 2000,
        configured: true,
        loadError: '',
        loadingVoices: false,
        filterGender: 'all',
        filterLanguage: currentLocaleVoiceLang(),
        previewingId: null,
        previewAudio: null,
        previewCache: {},   // voice_id -> audio_url（后端也有缓存，这里是防连点）
        previewError: '',
      };
    },
    computed: {
      availableLanguages: function () {
        var seen = {};
        var langs = [];
        this.voices.forEach(function (v) {
          if (!seen[v.language]) { seen[v.language] = true; langs.push(v.language); }
        });
        return langs.map(function (l) { return { k: l, t: LANGUAGE_LABELS[l] || l }; });
      },
      filteredVoices: function () {
        var self = this;
        return this.voices.filter(function (v) {
          if (self.filterGender !== 'all' && v.gender !== self.filterGender) return false;
          if (self.filterLanguage !== 'all' && v.language !== self.filterLanguage) return false;
          return true;
        });
      },
      genderLabel: function () {
        return function (v) {
          if (!v.gender || !global.t) return '';
          var key = v.gender === 'child' ? 'voice_gender_child' : 'tts_filter_gender_' + v.gender;
          var label = global.t(key);
          return label === key ? v.gender : label;
        };
      },
      langLabel: function () {
        return function (v) { return LANGUAGE_LABELS[v.language] || v.language; };
      },
    },
    mounted: function () {
      this.fetchVoices();
      // 跟随右上角语言切换器：切界面语言时音色语言筛选同步切换
      var self = this;
      this._localeHandler = function (payload) {
        var lang = localeToVoiceLang(payload && payload.locale);
        if (lang !== 'all') self.filterLanguage = lang;
      };
      if (global.ZJTi18n && global.ZJTi18n.on) {
        global.ZJTi18n.on('locale-changed', this._localeHandler);
      }
    },
    beforeUnmount: function () {
      this.stopPreview();
      if (global.ZJTi18n && global.ZJTi18n.off && this._localeHandler) {
        global.ZJTi18n.off('locale-changed', this._localeHandler);
      }
    },
    methods: {
      langOptionLabel: function (langKey) {
        return LANGUAGE_LABELS[langKey] || langKey;
      },
      fetchVoices: async function () {
        this.loadingVoices = true;
        this.loadError = '';
        try {
          var data = await global.VoiceLibraryApi.listVoices({ page_size: 300, provider: 'volcengine' });
          this.voices = data.voices || [];
          this.powerTiers = data.power_tiers || [];
          this.maxTextLength = data.max_text_length || 2000;
          this.configured = !!data.configured;
          // 计价档位上抛给父页面（预计消耗展示用，避免父组件重复请求）
          this.$emit('tiers-loaded', this.powerTiers);
        } catch (e) {
          this.loadError = (e && e.message) || global.t('tts_voice_load_failed');
        } finally {
          this.loadingVoices = false;
        }
      },
      select: function (voice) {
        if (!voice || voice.id === this.modelValue) return;
        this.$emit('update:modelValue', voice.id);
        this.$emit('voice-selected', voice);
      },
      estimateCost: function (charCount) {
        return global.VoiceLibraryApi.estimatePower(charCount, this.powerTiers);
      },
      stopPreview: function () {
        if (this.previewAudio) {
          this.previewAudio.pause();
          this.previewAudio = null;
        }
      },
      playPreview: async function (voice) {
        this.previewError = '';
        if (this.previewingId === voice.id) { this.stopPreview(); this.previewingId = null; return; }
        this.stopPreview();
        this.previewingId = voice.id;
        try {
          var url;
          if (this.previewCache[voice.id]) {
            url = this.previewCache[voice.id];
          } else {
            var data = await global.VoiceLibraryApi.previewVoice(voice.id);
            url = data.audio_url;
            this.previewCache[voice.id] = url;
          }
          if (this.previewingId !== voice.id) return; // 已切换目标，丢弃
          var audio = new Audio(url);
          var self = this;
          audio.onended = function () { self.previewingId = null; };
          audio.onerror = function () { self.previewingId = null; self.previewError = global.t('voice_preview_failed'); };
          this.previewAudio = audio;
          audio.play();
        } catch (e) {
          this.previewingId = null;
          this.previewError = (e && e.message) || global.t('voice_preview_failed');
        }
      },
    },
    template: `
      <div class="voice-picker">
        <div v-if="!configured" class="status danger" style="margin-bottom: 8px;">
          {{ $t('voice_picker_not_configured') }}
        </div>
        <div v-if="loadError" class="status danger" style="margin-bottom: 8px;">{{ loadError }}</div>
        <div v-if="loadingVoices" class="muted" style="padding: 12px 0;">{{ $t('voice_library_loading') }}</div>

        <template v-else>
          <div style="display: flex; gap: 8px; margin-bottom: 8px; flex-wrap: wrap; align-items: center;">
            <button v-for="opt in [{k:'all',t:'tts_filter_gender_all'},{k:'female',t:'tts_filter_gender_female'},{k:'male',t:'tts_filter_gender_male'}]"
              :key="'g-' + opt.k" class="btn secondary" style="padding: 2px 12px; font-size: 13px;"
              :style="filterGender === opt.k ? 'border-color: var(--primary); color: var(--primary);' : ''"
              @click="filterGender = opt.k">{{ $t(opt.t) }}</button>
            <select v-model="filterLanguage" class="input" style="width: auto; padding: 2px 8px; font-size: 13px; flex: 0 1 110px;" :title="$t('tts_language_filter_follow_hint')">
              <option value="all">{{ $t('tts_filter_language_all') }}</option>
              <option v-for="l in availableLanguages" :key="l.k" :value="l.k">{{ langOptionLabel(l.k) }}</option>
            </select>
            <span class="muted" style="font-size: 12px;">{{ filteredVoices.length }} {{ $t('tts_voice_count_suffix') }}</span>
          </div>

          <div style="display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 8px; max-height: 380px; overflow-y: auto; padding: 2px;">
            <div v-for="v in filteredVoices" :key="v.id"
              style="border: 1px solid var(--border); border-radius: 8px; padding: 10px; cursor: pointer; position: relative;"
              :style="modelValue === v.id ? 'border-color: var(--primary); background: rgba(25,118,210,0.06);' : ''"
              @click="select(v)">
              <div v-if="modelValue === v.id"
                style="position: absolute; top: 6px; right: 8px; color: var(--primary); font-weight: 700;">✓</div>
              <div style="font-weight: 600; font-size: 14px; margin-bottom: 4px; padding-right: 16px;">{{ v.name }}</div>
              <div style="font-size: 12px; color: var(--muted); line-height: 1.4; height: 2.8em; overflow: hidden;">{{ v.description }}</div>
              <div style="display: flex; gap: 4px; flex-wrap: wrap; margin-top: 6px;">
                <span style="font-size: 11px; background: var(--border); border-radius: 8px; padding: 0 6px;">{{ genderLabel(v) }}</span>
                <span style="font-size: 11px; background: var(--border); border-radius: 8px; padding: 0 6px;">{{ v.style }}</span>
                <span v-if="langLabel(v)" style="font-size: 11px; background: var(--border); border-radius: 8px; padding: 0 6px;">{{ langLabel(v) }}</span>
              </div>
              <button class="btn secondary" style="width: 100%; margin: 8px 0 0; padding: 2px 0; font-size: 12px;"
                :disabled="previewingId === v.id"
                @click.stop="playPreview(v)">
                {{ previewingId === v.id ? $t('voice_preview_playing') : '▶ ' + $t('voice_library_preview') }}
              </button>
            </div>
          </div>
          <div v-if="previewError" class="status danger" style="margin-top: 8px;">{{ previewError }}</div>
          <div v-if="!filteredVoices.length" class="muted" style="padding: 12px 0;">{{ $t('voice_library_empty') }}</div>
        </template>
      </div>
    `,
  };

  global.VoicePicker = VoicePicker;
})(window);
