# 第三方来源

`video/douyin.py`、`video/kuaishou.py`、`video/xiaohongshu.py` 里的页面操作（选择器、上传和发布的步骤、
抖音的「自主声明」、快手的 Joyride 遮罩处理等）改写自
[social-auto-upload](https://github.com/dreammis/social-auto-upload)（MIT License，Copyright (c) 2023 dreammis）。
改写内容：去掉 cookie 文件、日志、CLI 依赖，改成从 InfoHub 的会话保险箱取登录态、把更新后的登录态交回；
所有「一直等」的循环都加了时限；抖音加了「仅自己可见」；小红书的声明改成 AI 内容声明。

`../browser/stealth.min.js` 来自 [puppeteer-extra 的 extract-stealth-evasions](https://github.com/berstend/puppeteer-extra)（MIT），
经 social-auto-upload 带过来，原样使用。

B 站上传调用 [biliup](https://github.com/biliup/biliup)（biliup-rs，MIT）的命令行。

---

MIT License (social-auto-upload)

Copyright (c) 2023 dreammis

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
