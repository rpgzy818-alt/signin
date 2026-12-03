  function bindWalkin() {
    var form = $("#walkin-form"); if (!form) return;
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var msg = $("#walkin-msg");
      // 区号与号码分开取，规则与报名表一致：86 严格 11 位，其他区号 4—15 位。
      // 号码统一只留数字——海外号常带空格/连字符
      var cc = ((form.elements.cc && form.elements.cc.value) || "").replace(/\D/g, "") || "86";
      var d = { name: form.name.value.trim(),
        phone: (form.phone.value || "").replace(/\D/g, ""),
        phone_code: cc,
        gender: form.gender ? form.gender.value : "",
        openid: getOpenid() };
      if (!d.name) { msg.textContent = "请填写姓名"; return; }
      if (cc === "86") {
        if (!/^1[3-9]\d{9}$/.test(d.phone)) { msg.textContent = "手机号格式不正确，请填写 11 位大陆手机号"; return; }
      } else if (!(d.phone.length >= 4 && d.phone.length <= 15)) {
        msg.textContent = "请填写有效号码"; return;
      }
      postJ("/walkin", d).then(function (res) {
        if (!res.body.ok) { msg.textContent = "补录失败，请重试"; return; }
        toast("补录并签到成功");
        // 后端已经把报名名单和签到记录一起写好了（channel=现场补录，状态=已签到），
        // 这里用返回值就地更新本地状态，不依赖再拉一次 /me：
        // iOS 微信的 go() 走 history.replaceState，既不触发 hashchange，也不会走
        // routeByState→onCheckinEnter，签到页会原样停在上一次的「现场登记」DOM 上。
        // 结果就是补录完看着像没成功，再点一次又进补录表单——来回鬼打墙。
        ME_STATE = {
          ok: true, state: "checked_in", registered: true, checked_in: true,
          checked_at: res.body.checked_at || "", method: "walkin",
          name: d.name, credential_code: res.body.credential_code || "",
          created_at: (ME_STATE && ME_STATE.created_at) || "",
          is_staff: !!(ME_STATE && ME_STATE.is_staff), closed: false, closed_at: null
        };
        // 清表单：同一个人一般不会连补两次，留着旧值容易被下一位直接提交上去。
        // reset 不会触发 input，区号回 86 了手机号的 maxlength 还停在 15，
        // 补一次 input 让 bindCcInput 把上限一起同步回来。
        try {
          form.reset();
          if (form.elements.cc) form.elements.cc.dispatchEvent(new Event("input"));
          syncSignupLabels();
        } catch (e) {}
        setTimeout(function () {
          go("checkin");
          onCheckinEnter();     // 补一次重绘：replaceState 那条路不会自己触发
        }, 800);
      }).catch(function () { msg.textContent = "网络异常，请重试"; });
    });
  }

  // ---- 核销 ----
  // 核销结果渲染：签到台上要一眼看出「能不能进」，所以状态用横条、姓名用大字
  function vfMethod(m) {
    return ({ self: "自助签到", verify: "工作人员核销", walkin: "现场补录" })[m] || "已签到";
  }
  // P8-b 离线核销队列：断网时把「已核对身份、点了确认」的意图暂存本地，
  // 联网后自动补传。去重靠后端 registration_id 唯一索引（P8-a），
  // 前端只管存与传，不判断是否重复——那会引入客户端时钟与状态不一致。
  var OFFLINE_KEY = "checkin_offline_queue";
  // 上限必须盖住「单场最多 300 人 + 现场断网」这个最坏情况，留一截余量。
  // 原来是 200：一场 300 人、断网半小时正好撞满，之后每次确认都存不进去。
  // 500 条 JSON 约 150KB，localStorage 5MB 装得下，容量不是约束。
  var OFFLINE_MAX = 500;
  // 单批条数必须与后端 routers/staff.py 的上限一致。两边不一致的后果不是一句报错，
  // 而是队列一旦超过 50 条就永远传不上去：前端整批发、后端整批拒、前端静默吞掉。
  var OFFLINE_BATCH = 50;
  var OFFLINE_TIP_AT = 0;        // 补传失败提示的节流时间戳
  function offlineQueue() {
    try { return JSON.parse(localStorage.getItem(OFFLINE_KEY) || "[]") || []; }
    catch (e) { return []; }
  }
  // 返回值用字符串而不是布尔：调用处必须区分「本地队列满了」和「写不进去」。
  // 两者对工作人员的处置完全相反——满了要去找信号补传，写不进去得换设备；
  // 原来统一返回 false，界面一律说「网络异常」，人就会一直重试一个永远不会成功的事。
  function offlinePush(item) {
    var q = offlineQueue();
    if (q.length >= OFFLINE_MAX) return "full";
    q.push(item);
    try { localStorage.setItem(OFFLINE_KEY, JSON.stringify(q)); refreshOfflineBadge(); return "ok"; }
    catch (e) { return "error"; }
  }
  function offlineSave(q) {
    try { localStorage.setItem(OFFLINE_KEY, JSON.stringify(q)); } catch (e) {}
  }

  // 待补传角标：这个数字是工作人员判断「要不要举着手机去找信号」的唯一依据，
  // 藏起来等于让人闭着眼睛干活。
  function refreshOfflineBadge() {
    var el = $("#vf-offline");
    if (!el) return;
    var n = offlineQueue().length;
    el.textContent = n ? "待补传 " + n + " 条" : "";
    el.style.display = n ? "block" : "none";
    if (!n) el.classList.remove("vf-offline-warn");
  }
  function markOfflineBadgeWarn() {
    var el = $("#vf-offline");
    if (el && offlineQueue().length) el.classList.add("vf-offline-warn");
  }

  // 补传失败必须让人看见。navigator.onLine 只表示「有网卡」，不代表「能连上服务器」：
  // 连着 WiFi 但没有外网时请求会失败、队列原样保留，静默吞掉的结果是工作人员
  // 以为都传完了，回去一查全是没入库的。
  function notifyOfflineSyncFailed() {
    var now = Date.now();
    if (now - OFFLINE_TIP_AT < 30000) return;   // 30 秒一次，避免每刷一次页面就弹一遍
    OFFLINE_TIP_AT = now;
    markOfflineBadgeWarn();
    toast("离线记录补传失败，请检查网络后重试");
  }

  var SYNC_OK = 0;
  function syncOfflineQueue() {
    if (!navigator.onLine) return;
    var q = offlineQueue();
    if (!q.length) return;
    SYNC_OK = 0;
    syncOfflineBatch(q.slice(0, OFFLINE_BATCH));
  }

  function syncOfflineBatch(slice) {
    api("/verify/offline-sync", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items: slice })
    }).then(function (r) {
      if (!r.ok || !r.body.ok) { notifyOfflineSyncFailed(); return; }
      var rows = (r.body.rows || []);
      // 只移除已确认入库的（checked / already）；rejected 留着等人工处理，
      // 但不能无限重试同一个坏凭证——记一次失败次数后丢弃。
      // 注意下标基准是 slice 而不是整个队列：分片后按 q[i] 取会拿错条目。
      var done = 0, keep = [];
      rows.forEach(function (res, i) {
        if (res.status === "checked" || res.status === "already") { done++; return; }
        var it = slice[i];
        it._fail = (it._fail || 0) + 1;
        if (it._fail < 3) keep.push(it);
      });
      for (var i = rows.length; i < slice.length; i++) keep.push(slice[i]);
      // 新队列 = 本批没入库的 + 还没提交的（保持原顺序，避免补传顺序错乱）
      offlineSave(keep.concat(offlineQueue().slice(slice.length)));
      SYNC_OK += done;
      var rest = offlineQueue();
      // 本批一条都没入库就停：继续递归只会在同一批坏凭证上空转
      if (rest.length && done > 0) {
        syncOfflineBatch(rest.slice(0, OFFLINE_BATCH));
        return;
      }
      if (SYNC_OK) toast("离线核销已补传：成功 " + SYNC_OK + " 条");
      if (rest.length) notifyOfflineSyncFailed();
      refreshOfflineBadge();
    }).catch(function () { notifyOfflineSyncFailed(); });
  }

  function vfRenderLookup(r, token, code) {
    var box = $("#verify-result");
    var html = '<div class="vf-card">';
    html += '<div class="vf-bar vf-bar-' + (r.checked_in ? "warn" : "ok") + '">' +
      (r.checked_in ? "已签到，请勿重复核销" : "可签到") + '</div>';
    html += '<div class="vf-body">';
    html += '<div class="vf-name">' + esc(r.name) + '</div>';
    html += '<div class="vf-phone">' + esc(r.phone) + '</div>';
    if (r.checked_in) {
      html += '<div class="vf-when">' + vfMethod(r.method) + ' · ' + fmtTime(r.checked_at) + '</div>';
    } else {
      html += '<button type="button" class="vf-confirm" id="verify-confirm">确认签到</button>';
    }
    html += '</div></div>';
    box.innerHTML = html;
    // 联网时预取离线签名凭证（短时有效），断网点确认才能本地暂存。
    // 预取是异步的而按钮是同步绑定的：不锁住按钮，网慢时工作人员一点就撞上
    // offlineToken 还是空的，直接被告知「无法离线登记」——网络越差越容易撞，
    // 而网络差正是这个功能存在的全部理由。
    var offlineToken = "";
    var cf = $("#verify-confirm");
    if (cf) {
      var settleConfirm = function () {
        cf.disabled = false;
        cf.textContent = offlineToken ? "确认签到" : "确认签到（离线不可用）";
      };
      if (navigator.onLine) {
        cf.disabled = true;
        cf.textContent = "离线准备中…";
        // 3 秒拿不到就当拿不到：现场不能让人盯着转圈等，他还要去核下一个人
        setTimeout(function () { if (!offlineToken) settleConfirm(); }, 3000);
        api("/verify/offline-token?token=" + encodeURIComponent(token) +
            "&code=" + encodeURIComponent(code)).then(function (rr) {
          if (rr.ok && rr.body.ok) offlineToken = rr.body.offline_token || "";
          settleConfirm();
        }).catch(function () { settleConfirm(); });
      }
    }
    if (cf) cf.addEventListener("click", function () {
      cf.disabled = true;
      cf.textContent = "正在签到…";
      postJ("/verify/confirm", { token: token, code: code }).then(function (rr) {
        if (rr.body && rr.body.ok) {
          toast("核销成功");
          var fc = $("#vf-code");
          if (fc) { fc.value = ""; fc.focus(); }
          // 重新查一次拿后端真实的签到时间：前端本地时间可能是别的时区，
          // 显示成 02:01 这种就会让工作人员以为核销错了
          api("/verify/lookup?token=" + encodeURIComponent(token) +
              "&code=" + encodeURIComponent(code)).then(function (res2) {
            if (res2.body && res2.body.found) vfRenderLookup(res2.body, token, code);
          });
        } else {
          cf.disabled = false;
          cf.textContent = offlineToken ? "确认签到" : "确认签到（离线不可用）";
          toast((rr.body && rr.body.detail) || "核销失败，请重试");
        }
      }).catch(function () {
        cf.disabled = false;
        cf.textContent = offlineToken ? "确认签到" : "确认签到（离线不可用）";
        // P8-b：断网时把已核对身份的核销意图暂存本地，联网后自动补传。
        // 没有离线签名凭证（预取失败/过期）就不能暂存——宁可让工作人员
        // 走补录台，也不能存一个补传时会被拒的无效凭证。
        var pushRes = offlineToken ? offlinePush({
              token: token, offline_token: offlineToken,
              checked_at: new Date().toISOString(), code: code
            }) : "";
        if (pushRes === "ok") {
          toast("已离线登记，联网后自动补传");
          var fc0 = $("#vf-code"); if (fc0) { fc0.value = ""; fc0.focus(); }
          box.innerHTML = '<div class="vf-card vf-empty"><b>已离线登记</b>' +
            '<span>网络恢复后会自动补传，请勿重复核销此人。</span></div>';
        } else if (pushRes === "full") {
          // 说清是"本地满了"而不是"网络异常"：这句直接决定他去不去找信号
          toast("本机离线记录已满（" + OFFLINE_MAX + " 条），请先联网补传再登记");
        } else {
          toast("网络异常，且无法离线登记，请稍后重试");
        }
      });
    });
  }

  function bindVerify() {
    var form = $("#verify-form"); if (!form) return;
    refreshOfflineBadge();   // 上次没传完的，一进来就让人看见
    // 换 hash 进核销页不会重跑 bindVerify，不在这里补一下，
    // 第二次进来看到的还是上次那个数字（甚至空着）
    window.addEventListener("hashchange", function () {
      if (String(location.hash || "").indexOf("verify") >= 0) refreshOfflineBadge();
    });
    var codeEl = $("#vf-code");
    // 凭证码统一大写：后台存的是大写 hex，小写输入查不到，输错一次就要重来
    if (codeEl) codeEl.addEventListener("input", function () {
      var p = this.selectionStart;
      this.value = this.value.toUpperCase().replace(/[^0-9A-F]/g, "");
      this.setSelectionRange(p, p);
    });
    // 工作人员扫用户凭证码进来时，凭证码已经带在地址里，直接填好
    var pre = hashParam("code");
    if (pre) {
      form.code.value = String(pre).toUpperCase();
      var tip = $("#verify-result"), isStaff = STAFF_INFO && STAFF_INFO.is_staff;
      if (tip) tip.innerHTML = isStaff
        ? '<div class="state-box state-info">凭证码已带入，点「查询」核对</div>'
        : '<div class="state-box state-warn">凭证码已带入，填写核销凭据后点「查询」</div>';
      if (!isStaff && form.token) form.token.focus();
    }
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var token = form.token.value.trim(), code = form.code.value.trim();
      if (!token || !code) { toast("请填写凭据与凭证码"); return; }
      if (code.length !== 8) { toast("凭证码是 8 位，请核对"); return; }
      api("/verify/lookup?token=" + encodeURIComponent(token) + "&code=" + encodeURIComponent(code))
        .then(function (res) {
          var box = $("#verify-result");
          if (!res.body.ok && res.status === 404) {
            box.innerHTML = '<div class="vf-card vf-empty"><b>未找到报名记录</b>' +
              '<span>核对凭证码是否输错；没有线上报名的人，请带到补录台登记。</span></div>';
            return;
          }
          if (!res.body.found) {
            box.innerHTML = '<div class="vf-card vf-empty"><b>未找到报名记录</b>' +
              '<span>核对凭证码是否输错；没有线上报名的人，请带到补录台登记。</span></div>';
            return;
          }
          vfRenderLookup(res.body, token, code);
        })
        .catch(function () {
          $("#verify-result").innerHTML =
            '<div class="vf-card vf-empty"><b>网络异常</b><span>稍后重试，或让用户走现场补录。</span></div>';
        });
    });
  }

  // ---- 已报名自动回到成功页 ----
  // 只在「默认入口」上自动跳：分享链接、扫码、直接打开域名都算。
  // 用户明确要去签到页 / 核销页 / 后台时不打扰，避免把他从正在做的事上拽走。
  function autoResume() {
    var route = currentRoute();
    if (route && route !== "intro") return;
    var oid = getOpenid();
    if (!oid) return;
    api("/me?openid=" + encodeURIComponent(oid)).then(function (res) {
      var d = res.body || {};
      if (!d.ok || !d.registered) return;
      try {
        sessionStorage.setItem("cred", JSON.stringify({
          code: d.credential_code || "",
          name: d.name || ""
        }));
      } catch (e) {}
      go("success");
    }).catch(function () {});
  }

