\ProvidesClass{resume}
\LoadClass[11pt]{article}
\usepackage{array}
\def\name#1{\def\@name{#1}}
\def\@addresses{}
\def\address#1{\g@addto@macro\@addresses{\par\centerline{#1}}}
\let\ori@document=\document
\renewcommand{\document}{\ori@document\centerline{\@name}\@addresses}
\newenvironment{rSection}[1]{\par\textbf{#1}\begin{list}{}{}\item[]}{\end{list}}
\newenvironment{rSubsection}[4]{\textbf{#1} \hfill #2 \\ #3 \hfill #4 \begin{list}{\textbullet}{}}{\end{list}}
