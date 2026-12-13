set nocompatible
filetype plugin indent on
syntax enable

" Search
set ignorecase smartcase incsearch hlsearch showmatch

" Files: keep backup/swap/undo out of the working directory
set autoread fileformat=unix
set backup
set backupdir=~/.vim/.backup/,.
set directory=~/.vim/.swap/,.
set undodir=~/.vim/.undo/,.

" Quiet
set noerrorbells novisualbell t_vb= belloff=all

" UI
set number ruler wildmenu nowrap

" Indentation: tabs, width 4
set noexpandtab shiftwidth=4 tabstop=4 autoindent smartindent cindent

" Colors (tokyonight-night is downloaded by install.sh)
set background=dark termguicolors
silent! colorscheme tokyonight-night
