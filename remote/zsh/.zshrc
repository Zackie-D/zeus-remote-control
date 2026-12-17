# Scoped to an interactive terminal launched by Zeus.
if [[ -r "$HOME/.zshrc" ]]; then
    ZDOTDIR="$HOME"
    source "$HOME/.zshrc"
fi
root="$HOME/.local/share/zeus-remote"
if ! (( $+functions[omz] )); then
    if [[ -r "$HOME/.oh-my-zsh/oh-my-zsh.sh" ]]; then export ZSH="$HOME/.oh-my-zsh"
    elif [[ -r "$root/oh-my-zsh/oh-my-zsh.sh" ]]; then export ZSH="$root/oh-my-zsh"; fi
    if [[ -n "$ZSH" && -r "$ZSH/oh-my-zsh.sh" ]]; then
        ZSH_THEME=robbyrussell
        plugins=(git)
        zstyle ':omz:update' mode disabled
        source "$ZSH/oh-my-zsh.sh"
    fi
fi
if [[ -f "$HOME/miniforge3/etc/profile.d/conda.sh" ]] && ! (( $+functions[conda] )); then
    source "$HOME/miniforge3/etc/profile.d/conda.sh"
fi
source "$root/tools.zsh"
if ! (( $+functions[_zsh_autosuggest_start] )) && [[ -r /usr/share/zsh-autosuggestions/zsh-autosuggestions.zsh ]]; then
    source /usr/share/zsh-autosuggestions/zsh-autosuggestions.zsh
fi
if ! (( $+functions[_zsh_highlight] )) && [[ -r /usr/share/zsh-syntax-highlighting/zsh-syntax-highlighting.zsh ]]; then
    source /usr/share/zsh-syntax-highlighting/zsh-syntax-highlighting.zsh
fi
unset root
