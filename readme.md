在windows的wsl子系统中运行, 学习次项目;

# 安装 pip（如果还没有）
apt install python3-pip -y

# 看到版本号就说明装好了
pip3 --version

# 1. 进入你的项目文件夹
cd /hello-agent-me

# 2. 创建一个名为 venv 的虚拟环境（只需做一次）
python3 -m venv venv

# 3. 激活这个虚拟环境
source venv/bin/activate

# 如果你激活了虚拟环境，直接用 pip（此时 pip 指向的是虚拟环境里的）
pip install -r requirements.txt

# 如果下载卡住，可以临时换国内源（比如清华源），在命令后加上
pip3 install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

# 永久配置镜像源
pip config set global.index-url https://pypi.tuna.tsinghua.edu.cn/simple