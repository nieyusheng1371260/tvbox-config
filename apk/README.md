# 语音找剧 APK（安卓原生）

老人按住说话 → 通义千问听懂 → 搜剧出**海报+剧名** → 点一下 → 写到电视盒子首页**第一位**。

不需要服务器、不需要域名（App 直接发请求，没有浏览器跨域问题）。

---

## 一、构建 APK（用 Android Studio）

1. 装 **Android Studio**（<https://developer.android.com/studio>，自带 JDK 和 SDK）。
2. 打开 Android Studio → **Open** → 选这个目录：`D:\dsh\apk\tvbox-config\apk`
3. 等它自动下载 Gradle 和依赖（第一次比较久，需联网）。
   - 如果提示缺 Gradle Wrapper：菜单 `File → Settings → Build, Execution, Deployment → Build Tools → Gradle`，
     选 **Use Gradle from 'gradle-wrapper.properties'**，或点 **Generate Gradle Wrapper**。
4. 菜单 **Build → Build App(s) → Build APK(s)**。
5. 构建完点 **locate**，拿到 `app/build/outputs/apk/debug/app-debug.apk`。

## 二、装到老人手机

- 把 `app-debug.apk` 发到手机（微信/QQ/U盘），点开安装（允许"未知来源"）。
- 或手机连电脑，Android Studio 直接 Run 到手机。

## 三、首次使用

1. 打开 App（图标是个麦克风）→ 首次会问**麦克风权限**，允许。
2. 点 **⚙️ 设置**，填：
   - 通义千问 API Key
   - GitHub Token（有 `zxlik/tvbox-config` 写权限）
   - 用户名/仓库默认 `zxlik` / `tvbox-config`
3. 按住蓝色按钮说话，比如"我想看三国演义"。
4. 出现海报+剧名 → **点一下** → 提示"已加入"。
5. 到电视上**重新打开盒子 App**，首页第一个就是它（等构建约 3~5 分钟）。

> 说不清也可以直接用下面的输入框打剧名。

## 四、说明

- 密钥只存在**本手机**（SharedPreferences），不上传。
- 千问音频模型按秒计费，老人每次几秒，**每月几元以内**。
- 改 key：设置里直接改。

## 五、常见构建问题

- **Gradle 下载慢**：在 `gradle.properties` 里可加国内镜像，或开代理。
- **AGP 版本报错**：Android Studio 会提示升级/降级，按提示点一下即可。
- **minSdk 24**：安卓 7.0 及以上都能装。
