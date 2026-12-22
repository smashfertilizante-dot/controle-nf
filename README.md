# ControleNF

Controle de Notas Fiscais da FITTHOS Agroscience (uso interno).

## Instalar

1. Baixe o **ControleNF-Setup.exe** da [versão mais nova](https://github.com/smashfertilizante-dot/controle-nf/releases/latest).
2. Abra e siga o instalador. Não precisa de administrador.
3. Precisa do Python 3.12 instalado ([python.org](https://www.python.org/downloads/)). Na primeira abertura o sistema se prepara sozinho.

O programa fica em `C:\Users\<usuário>\ControleNF`, com atalho no menu Iniciar e na Área de Trabalho.

## Atualizações

Toda vez que abre, o ControleNF procura uma versão nova aqui no GitHub e se atualiza sozinho.
A pasta `dados` (notas, banco e login) nunca é alterada nem enviada para o GitHub.
O registro das atualizações fica em `dados\atualizacao.log`.

## Publicar uma versão nova

```powershell
.\instalador\publicar.ps1 -Versao 1.0.1 -Publicar
```
