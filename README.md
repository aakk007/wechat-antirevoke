# WeChat 防撤回（微信 4.x 通杀补丁工具）

在**本机 Weixin.dll 里改 1 个字节**（`89` → `29`），撤回后**原文保留 + 同时显示「xx撤回了一条消息」**；
再在段尾代码洞里挂一段 128 字节静态补丁，把提示改成**「xx撤回了一条消息 已阻止」**。

不装驱动、不注入外挂、不代理 DLL、不联网、不需要常驻进程。改的是本机 DLL 文件一个字节。

---

## 1. 原理

来源：吾爱破解教程 `tid=2135034`（微信 4.1.15.56 防撤回）。教程的方案是「两条都打」，本工具采用其中
**(B) 这一条**，在 4.2.1.11 / 4.2.1.52 上实测有效（下面反汇编用的是 4.2.1.11 地址，新版见 §2 表）。

撤回时客户端会把「原消息正文长度」写回消息对象，然后再把提示文本盖上去：

```asm
0x22C928D   mov [rsi+0x248], rax     ; (B) 把正文字节数写回长度字段
...
0x22C92C5   test al, al              ; (D) 判断要不要替换
0x22C92C7   jne  <替换分支>
0x22C92D4   lea  rcx, [rbp+0x170]
0x22C92DB   call 0xF24790            ; (F) 造撤回提示
0x22C9302   call std::string::operator=   ; 把提示写进消息正文
```

补丁只改 **(B) 一条指令**：

```asm
0x22C928D   48 89 86 48 02 00 00   mov [rsi+0x248], rax
        ->
0x22C928D   48 29 86 48 02 00 00   sub [rsi+0x248], rax   ; 长度自减为 0
```

长度字段归零后，正文不会再被提示文本覆盖掉（原文留在库里、界面上也照旧显示），
而撤回提示仍然由 (F) 正常生成并插入 —— 于是**原文和「xx撤回了一条消息」同时存在**。

> 4.2.1.11 上实测结论：
> - 只改 (D)（`84 C0`→`31 C0`）：提示出现、原文丢失 —— 无效
> - 改 (E)（`jne`→无条件 `jmp`）：提示出现、原文丢失 —— 无效
> - 把整个函数入口短路成 `mov eax,1; ret`：原文保留、**无提示**
> - **只改 (B)：原文保留 + 提示保留** ✅

## 2. 本机实测定位表

| 项 | 4.1.15.56（教程） | 4.2.1.11 | **4.2.1.52（现行）** |
|---|---|---|---|
| 撤回处理函数 | 0x230B9A0..0x230C5EA | 0x22C8AE0..0x22C972A | 0x232AB80..0x232B7CA（size 均为 0xC4A） |
| **(B) 长度写回（补丁点）** | **0x230C14D** | 0x22C928D | **0x232B32D：`48 89 86 48 02 00 00` → `48 29 86 48 02 00 00`** |
| (D) 判返回值 | 0x230C185 | 0x22C92C5 | 0x232B365 `84 C0`（4.2 上改这条无效） |
| (E) 替换分支 | 0x230C3CE | 0x22C92C7 | 0x232B367 `0F 85 41 02 00 00` |
| (F) 造提示 | 0x230C19B | 0x22C92DB `call 0xF24790` | 0x232B37B `call 0xF41FA0` |
| ImageBase / TimeDateStamp | 0x180000000 / 0x6AD083C8 | 0x180000000 / 0x6B069AB7 | 0x180000000 / 0x6B1673E7 |
| DllCharacteristics | 0x160（无 CFG） | 0x160（无 CFG） | 0x160（无 CFG） |
| 移动赋值 std::string::operator= | — | 0xFF030 | 0xFDD90（**移动**语义，偷走源指针；函数体前 24 字节与旧版完全相同） |
| DLL 自己的 malloc | — | 0x77A8A6C | 0x7BC91DC（旧版 16 字节特征在新版唯一命中） |
| 后缀补丁代码洞 | — | 0x77C1EE7（.text 段尾页内 281 字节） | 0x5CF7A08（.text 中间 `CC` 填充段，248 字节） |
| 后缀 hook 点 | — | 0x22C9302 | 0x232B3A2 `E8 E9 29 DD FD` → `E8 61 C6 9C 03` |

函数大小三次都是 `0xC4A`；`.text` 相对教程前移 `0x52EC0`，4.2.1.11 → 4.2.1.52 再前移 `0x6200A0`。
三个 build 的地址都写进 `wechat_antirevoke.py` 的 `KNOWN_BUILDS` 表，不在表里的版本只装 (B)。

## 3. 怎么用

双击 **`微信防撤回.exe`**（12.6 MB 单文件，GUI，不依赖 Python，不弹黑窗）。

界面走「液态玻璃」三层，一屏、三行字、一行按钮：

![界面](screenshot.png)

| 层 | 用在哪 | 做法 |
|---|---|---|
| 底层 · 内容卡 | 版本 / 位置 / 状态 | 实白卡片，背景一点都不透，只托住文字 |
| 中层 · 磨砂 | 下拉、右键菜单、弹窗 | 半透明 + 原生模糊，看得出是后压上去的 |
| 顶层 · 液态玻璃 | 按钮、下拉框、标题按钮 | 细亮边 + 上沿柔光；悬停只亮一点，不做泡泡、不描黑框 |

| 控件 | 作用 |
|---|---|
| 版本 | 列出本机所有 `Weixin.dll`（注册表 + 常见目录），多版本共存时选哪个打哪个 |
| 选择文件… | 手动指定一个 `Weixin.dll`（绿色版 / 装在非标准目录） |
| 位置 | 当前选中版本的目录 |
| 状态 | 已安装 / 未安装；后面跟微信是否在运行、几个进程 |
| 详情 | 微信版本、DLL 路径、补丁点 RVA、代码洞、备份是否存在 |
| 安装补丁 | 关微信 → 备份 → 改 DLL → 重开微信。永久生效 |
| 还原 | 从 `backups/` 还原 `Weixin.dll`，自动重开微信 |

窗口右上角是工具版本；**右键菜单 → 关于** 列出已适配的微信版本（当前 4.2.1.11、4.2.1.52）。
右键菜单还收着：刷新、选择文件、打开安装目录 / 日志、只打内存补丁、补丁后自动重开微信、还原、关于。

- 微信更新后，**双击重开工具**即可——不写死偏移，靠特征码重新定位。
- 写 `Program Files` 需要管理员：点按钮时会弹一次 UAC（点「是」），之后自动继续。打开工具本身不弹。
- 界面用 PySide6（Qt），单文件 exe 约 38MB，启动要多等 1 秒解包；不再依赖 tkinter。

### 更新

仓库：<https://github.com/aakk007/wechat-antirevoke>　下载：<https://github.com/aakk007/wechat-antirevoke/releases/latest>

启动 1 秒后会去 GitHub Releases 查一次版本号：

- 有新版 → 左下角出现「**vX.Y 已发布 · 点这里更新**」，点它下载 → 弹「立刻更新」→
  旧 exe 改名成 `.old` → 新版落到原路径 → 自己重开。任何一步失败都会回滚，不会留下半截文件。
- 已经最新 / 连不上 → 不打扰；右键菜单里也有「检查更新」可以手点。
- 请求会读 Windows 的代理设置（国内基本都要挂代理），读不到就直连。

命令行版（`wechat_antirevoke.py` 里的 CLI，打包好的 exe 是纯 GUI）：

```bat
python wechat_antirevoke.py --check        :: 只看定位结果和补丁状态
python wechat_antirevoke.py --mem          :: 内存补丁（立即生效，重启微信后失效）
python wechat_antirevoke.py --permanent    :: 关微信 -> 改 DLL -> 重开（永久）
python wechat_antirevoke.py --restore      :: 从备份还原
python wechat_antirevoke.py --dry-run      :: 只定位不写
```

微信更新后：**直接重开本工具**。工具不写死偏移，用指令形态特征扫描定位，会自动在 DLL 里重新找到补丁点：

```python
SIG_MAIN = rb"\x89\xC3(?:\x84\xC0|\x31\xC0)\x0F\x85....\x48\x8B\x95....\x48\x8D\x8D"
```

同时匹配「原版 `84 C0`」和「已打补丁 `31 C0`」，所以打过补丁的 DLL 也能正常识别、还原。
命中唯一 → 直接定位；命中多个 → 用前面的 `90 48 89 86 <disp32>` 交叉校验；命中 0 → 明确报「没找到特征」，不会瞎写。

---

## 4. 验证

```bat
:: 1. 打开工具，看这行
::    ● 补丁已安装  ∨  ○ 未安装补丁
::    右边：微信运行中 · 内存已生效 · 补丁点 0x22C92C5

:: 2. 要命令行核对字节
python wechat_antirevoke.py --check
::    4.2.1.52 应显示 (B) 长度写回 RVA 0x232B32D  原字节 48 89 86 48 02 00 00

:: 3. 功能验证：让对方撤回一条消息
::    期望：原文还在，界面上没有「xx撤回了一条消息」
```

打补丁是幂等的（已装过会提示，不会重复写）。

日志：`logs/gui-YYYYMMDD.log`

---

## 5. 还原

- 内存补丁：重启微信即失效，等价于还原。
- 盘补丁：点「备份还原」，或菜单 高级 → 还原原版。
  备份在 `backups/Weixin.dll.<版本>.bak`，是打补丁前的原始文件。

---

## 6. 排错

| 现象 | 原因 / 处理 |
|---|---|
| 底部提示「没找到撤回处理函数的指令特征」 | 微信版本结构变了。先用 `revokemsg` 字符串锚点重新定位，再把新特征补进 `SIG_MAIN` |
| 「特征命中 N 处，无法唯一确定」 | 同上，把命中的 RVA 打出来人工确认 |
| 「写盘失败 … 另一个程序正在使用」 | 微信还开着占用 DLL。勾着「自动重开微信」时工具会自己关；没勾就手动完全退出 |
| 「内存补丁 失败：字节不匹配」 | 进程里的 DLL 和盘上不是同一版本（微信刚更新完没重启），重启微信再点 |
| 打完没效果 | 确认打的是加载了 `Weixin.dll` 的那个 pid（工具会自动筛，辅助进程不加载它） |

---

## 7. 文件

```
WeChat Tools\
├── 微信防撤回.exe          GUI，双击即用（不依赖 Python，图标已嵌入，约 38MB）
├── wechat_gui.py           GUI 源码（v2.2：PySide6 液态玻璃三层界面 + 自带更新）
├── make_icon.py            生成 app.ico / app.png（Pillow 超采样绘制）
├── app.ico                 应用图标（玻璃底 + 白气泡 + 对勾，7 尺寸 16-256）
├── app.png                 标题栏小图标（96px）
├── wechat_antirevoke.py    底层逻辑：定位 / 内存补丁 / 盘补丁 / 还原
├── src\
│   ├── pe.py               极简 PE 解析
│   ├── scan1.py            侦察：字符串 + 指令特征扫描
│   ├── scan2.py            侦察：候选点反汇编 + 字符串 xref
│   └── scan3.py            侦察：.pdata 函数边界 / 调用者
├── backups\                DLL 备份（Weixin.dll.<版本>.bak，约 196MB/份）
└── logs\                   运行日志（gui-YYYYMMDD.log）
```

依赖（首次）：

```bat
python -m pip install pillow pyinstaller
python -m pip install PySide6-Essentials -i https://mirrors.aliyun.com/pypi/simple
:: 清华镜像没有 PySide6-Essentials 的 abi3 轮子，别用清华源
```

重新打包（约 50 秒，产物 38MB；`--onefile` 每次启动要解包 1 秒左右）：

```powershell
python make_icon.py
python -m PyInstaller --onefile --noconsole --clean --noconfirm --name 微信防撤回 `
  --icon app.ico --add-data "app.ico;." --add-data "app.png;." wechat_gui.py
```

---

## 8. 边界

- 只改本机进程内存 / 本机 DLL 文件，不碰服务器、不改协议。
- 微信更新会覆盖 DLL，盘补丁失效 → 重跑工具。
- 撤回是对方的意愿，防撤回改变的是对方预期，用不用自己判断。
- 本工具做的是"静默防撤回"；教程里那套「原文已留档」自定义提示需要额外写 64 字节桩并改 call 目标，跨版本要重新找空位，不划算，没做。

---

## 9. 踩坑记录（本项目的坑，按踩到的顺序）

### 9.1 教程的 (B) 才是关键，(D) 在 4.2 上无效

教程写「两条都打」，我先试了 (D)（`84 C0`→`31 C0`）和 (E)（`jne`→`jmp`），两次都是
「提示出现、原文丢失」。真正让原文保住的是 **(B)**：把 `mov [rsi+0x248],rax` 改成 `sub`，
长度自减为 0，正文不再被提示文本覆盖。(D) 在 4.2 上改了没用，别浪费时间。

### 9.2 改内存里的消息对象，UI 不显示

`0x22C9302` 那句 `call std::string::operator=` 把提示写进 `msg+0x250`。我在这句上挂 hook
改成自造文本，**UI 仍然显示原提示** —— 界面显示的是从消息列表/数据库来的内容，不是这个中间字段。
要改显示只能改「条目」，不是改字段。

### 9.3 磁盘补丁会覆盖内存实验

磁盘上打过「函数入口短路」补丁后，微信每次重启都加载它，我注入的内存 hook 不在新进程里。
用户连续 5 轮反馈「还是不行」，实际测的全是磁盘那份静默补丁。
**测试前必须三步核对**：磁盘字节 / 进程内存字节 / 进程启动时间。

### 9.4 函数入口短路 ≠ 教程效果

把 `0x22C8AE0` 入口改成 `mov eax,1; ret` 能让原文保留，但**撤回提示也没了**（调用方 `al=1`
就跳过 `0x22C9970`）。这是「静默防撤回」，和教程要的「原文+提示」不是一回事。

### 9.5 hook 崩溃的三个原因（都被踩过）

| 现象 | 根因 | 修法 |
|---|---|---|
| 效果出来但立刻闪退 | `call` 改 `jmp` 后 shellcode 结尾还写 `ret` | 结尾 `jmp` 回原 call 的下一条 |
| 一执行就崩、无规律 | 微信自身 DF=1，`rep movsb` 反向写穿栈 | 入口 `pushfq; cld`，出口 `popfq` |
| `call` 目标函数时崩 | `jmp` 进入时 rsp%16==0，push 7 个后变 8 | `sub rsp,0x808` |


### 9.7 加提示后缀「已阻止」：前 4 版全崩，第 5 版定位真因后成功

要改的是 0x22C9302 交给 std::string 移动赋值的那条运行时字符串。前 4 版全崩，
第 5 版先挂自写调试器抓到 0xC0000374 STATUS_HEAP_CORRUPTION，再反汇编 0xFF030 才看清真因。

**真因：0xFF030 是移动赋值，不是拷贝赋值。**

```asm
0xFF0A6  movups xmm0, [rdx]             ; 源 string 的 32 字节整体搬进目标
0xFF0A9  movups xmm1, [rdx + 0x10]
0xFF0B1  movups [rcx], xmm0
0xFF0B4  mov qword ptr [rdx + 0x10], 0  ; 源 size 清零 —— 源被移空
```

它把源 string 的 _Ptr **整个偷给目标**，目标析构时 free(_Ptr)。
前 4 版构造的「假 string」指向 DLL 映像里的常量字节，free 一个映像地址：
轻则堆元数据被写坏（0xC0000374），重则访问违例（0xc0000005，事件日志只写
「模块 unknown / 偏移 0」，因为出错地址根本不是合法堆块）。

**最终方案：纯磁盘静态补丁，不注入、不改内存。**

1. .text 段尾页内空位 0x77C1EE7（281 字节）写 128 字节 shellcode
2. 0x22C9302 的 E8 29 5D E3 FD（call 0xFF030）改成 E8 E0 8B 4F 05（call 代码洞）
   —— 仍是 call，返回地址照旧压在栈上，洞尾 ret 天然回到 0x22C9307
3. 洞内流程：

```asm
push rbx/rsi/rdi/r12/r13/r14          ; 全是 callee-saved，必须原样还原
mov  rbx, [src+0x10]                  ; 原文长度
mov  rax, [src+0x18]                  ; 容量
cmp  rax, 0x10 / jb                   ; <0x10 = SSO 短串，字符内联、[src] 不是指针
call 0x77A8A6C                        ; DLL 自己的 malloc（关键：必须走堆）
rep movsb                             ; 拷原文
写「 已阻止」（10 字节 20 E5 B7 B2 E9 98 BB E6 AD A2）
栈上摆 {ptr=新缓冲, size=len+10, cap=len+10} 的临时 string
call 0xFF030                          ; 原移动赋值，目标接管这块堆
还原寄存器 ; ret
```

三条硬约束：

- **缓冲区必须来自堆**（用 DLL 自己的 malloc，与 free 同源），指向映像常量必崩
- **call 换 call**，不要 call 换 jmp：jmp 时栈上少一个返回地址，.pdata 语义也丢了
- **SSO 分支必须判**：容量 < 16 时字符内联在结构体里，[src] 当指针用会读到垃圾长度

实测：提示显示为「大聪明 撤回了一条消息 已阻止」，5 个微信进程正常，无崩溃。

### 9.8 4.2.1.52 适配：.text 段尾没空位了，代码洞改到中间 CC 填充段

微信从 4.2.1.11 换到 4.2.1.52 后，特征码扫描一处没改就重新命中（B 点 0x22C928D → 0x232B32D），
说明「不写死偏移」这条路是对的；但三件与本 build 绑定的事要重做：

1. **代码洞**：4.2.1.52 的 `.text` 尾部 `rsize` 正好顶满、没有 0 字节空位。改成扫
   `cc{96,}` 填充段，拿到 0x5CF7A08（248 字节，前面紧跟 `f3 c3` 即 ret，且不被任何
   `.pdata` 函数区间覆盖），比自己加节区稳妥。
2. **malloc**：用 4.2.1.11 的 malloc 前 16 字节 `40 53 48 83 ec 20 48 8b d9 48 83 f9 e0 77 3c`
   在新 DLL 里搜，**唯一命中** 0x7BC91DC，反汇编头部指令一模一样。
3. **移动赋值**：hook 点（`b_rva+0x75`）后面那条 `call` 的目标反汇编直接读出 0xFDD90，
   其函数体前 24 字节与旧版 0xFF030 逐字节相同。

于是把「代码洞 / malloc / 移动赋值」三个地址收进 `KNOWN_BUILDS`（按 TimeDateStamp 索引），
128 字节 shellcode 改成模板 + 两条 `call` 的 rel32 现算：

```python
KNOWN_BUILDS = {
    0x6B069AB7: dict(ver="4.2.1.11", b_rva=0x22C928D, ma_rva=0xFF030,
                     malloc_rva=0x77A8A6C, cave_rva=0x77C1EE7),
    0x6B1673E7: dict(ver="4.2.1.52", b_rva=0x232B32D, ma_rva=0xFDD90,
                     malloc_rva=0x7BC91DC, cave_rva=0x5CF7A08),
}
```

自检：用模板重新生成 4.2.1.11 的 blob，必须与原来硬编码的 128 字节**逐字节相等**——
相等就证明 rel32 现算没错。写盘前还有两道闸：hook 点必须还是 `E8` 且目标等于表里的
`ma_rva`，代码洞区间必须全是 `CC/00`。

### 9.9 4.2.1.52 实测记录

| 检查 | 结果 |
|---|---|
| 特征码唯一性 | 命中 1 处，硬编码校验通过 |
| 盘补丁 | `0x232B32D: 48 89 86 … → 48 29 86 …`；`0x232B3A2: E8 E9 29 DD FD → E8 61 C6 9C 03` |
| 代码洞 | `0x5CF7A08` 写入 128 字节，区间原本 248 字节全 `CC` |
| 新进程内存 | pid 18968：`48 29 86 48 02 00 00` + hook `E8 61 C6 9C 03` + 代码洞字节一致 |
| 功能 | 未验（需要对方配合撤回一条消息） |

### 9.10 液态玻璃一直不生效：byref 喂不进 c_void_p

WINDOWCOMPOSITIONATTRIBDATA 的 Data 字段是 `c_void_p`。写成 `DATA(19, ctypes.byref(accent), size)`
会在赋值时就抛 `TypeError: cannot be converted to pointer`，而整个调用包在 try/except 里，
于是函数静默返回 False —— 界面看着「半透明」，其实是纯 alpha，背景文字一清二楚。
正确写法：

```python
d = DATA(19, ctypes.cast(ctypes.byref(accent), ctypes.c_void_p), ctypes.sizeof(accent))
```

判断到底有没有模糊，别靠眼睛：把整窗着色 alpha 降到 14 再截图——桌面文字**仍然是一团模糊的灰**，
说明 DWM 亚克力生效；字清晰可读，就只是透明，模糊没上。

### 9.11 Qt 界面的三条经验

- `WA_TranslucentBackground` + `Qt.FramelessWindowHint` 才能让亚克力透上来；普通窗口设了也没用。
- 内容卡用 253/250 的近乎不透明白，背景只从四边露一点；卡片用 240，桌面文字会隐约渗上来，很脏。
- 用 PowerShell 拼 Python 源码会把 UTF-8 中文字符串读坏（`Get-Content` 默认 ANSI）。合并/改文件一律走
  `python -c` 或直接写文件。这轮就把 `wechat_gui.py` 写坏过一次。

### 9.6 其它

- `keystone` 汇编源码不能带中文注释（内部 `encode('ascii')` 直接抛「Invalid mnemonic」，信息误导）
- PyInstaller `--onefile --windowed` 启动约 1 秒（解压），窗口闪烁用 `withdraw()` → `deiconify()` 消除
- tkinter 在 125% DPI 下用 `winfo_reqheight()` 自适应，写死 geometry 会留大片空白
- 本机没有 MSVC/MinGW，`frida` 没有 Python 3.14 轮子 → 只能手写机器码 + `keystone` 汇编
