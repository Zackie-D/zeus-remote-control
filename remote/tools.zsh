# Only sessions using the selected SSH master inherit the proxy.
proxyon() {
    local gateway="$ZEUS_PROXY_URL"
    if [[ -z "$gateway" ]]; then
        echo '请先在 Zeus Remote 上开启当前主机的代理通道，然后重新打开 SSH 终端。' >&2
        return 1
    fi
    if ! command curl --silent --fail --max-time 9 --proxy "$gateway" --noproxy "" --output /dev/null https://github.com/; then
        echo 'Mac 代理没有连通。请检查 Clash Verge 与 Zeus 的代理通道。' >&2
        return 1
    fi
    export http_proxy="$gateway" https_proxy="$gateway" HTTP_PROXY="$gateway" HTTPS_PROXY="$gateway"
    export NO_PROXY="${NO_PROXY:-${no_proxy:-localhost,127.0.0.1,::1}}"
    export no_proxy="$NO_PROXY"
    echo '已开启当前终端的 Mac 代理。'
}
proxyoff() {
    unset https_proxy http_proxy HTTPS_PROXY HTTP_PROXY
    echo '已关闭当前终端的 Mac 代理。'
}
rosjazzy() {
    if [[ -n "$CONDA_PREFIX" ]]; then
        print '请先 conda deactivate，再执行 rosjazzy，以免混用 Python。'
        return 1
    fi
    [[ -r /opt/ros/jazzy/setup.zsh ]] || { print 'ROS 2 Jazzy 尚未安装完毕。'; return 1; }
    export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
    source /opt/ros/jazzy/setup.zsh
}
export ZEUS_HOME="$HOME/zeus"
zeus() { cd -- "$ZEUS_HOME"; }
if [[ -o interactive && -z "$ZSH_EXECUTION_STRING" && "$PWD" = "$HOME" && -d "$ZEUS_HOME" ]]; then cd -- "$ZEUS_HOME"; fi
