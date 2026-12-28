# Release e versionamento

CloneGram segue Semantic Versioning (`MAJOR.MINOR.PATCH`) e faz bump de versão
por release/tag, não a cada PR.

## Cadência

- PRs normais entram em `main` sem alterar `__version__`; mudanças relevantes
  são registradas em `[Unreleased]` no `CHANGELOG.md`.
- A versão fica em uma única fonte: `clonegram/__init__.py:__version__` (TUI,
  backup e CLI consomem esse valor; `pyproject.toml` usa versão dinâmica via
  `attr`, sem segundo bump).
- No release, o commit `chore(release): vX.Y.Z` atualiza `__version__`, move a
  seção do `CHANGELOG.md` e só então recebe a tag `vX.Y.Z`.

## Checklist de release

1. Escolher a versão SemVer (breaking = `MAJOR`, feature = `MINOR`, fix = `PATCH`).
2. Atualizar `clonegram/__init__.py` (`__version__`).
3. Finalizar a seção do `CHANGELOG.md`: `## [X.Y.Z] - YYYY-MM-DD` e manter
   `## [Unreleased]` vazia no topo.
4. Atualizar docs/help/man se citarem a versão; rodar `pytest -q`,
   `ruff check clonegram tests`, `compileall` e `git diff --check`; o job
   `package` do CI valida build do wheel/sdist e smoke do console script.
5. Criar o commit `chore(release): vX.Y.Z` e a tag `vX.Y.Z`; enviar ambos.
6. Acompanhar `.github/workflows/release.yml`: testes, publicação da imagem
   GHCR (`vX.Y.Z` e `latest`) e criação da GitHub Release.
7. **A cada release/bump, atualizar a release:** o workflow extrai
   automaticamente a seção `[X.Y.Z]` do `CHANGELOG.md` e a envia como corpo da
   GitHub Release `vX.Y.Z`. Conferir que a tag, as notas e a imagem GHCR
   correspondem à versão publicada; se o workflow for reexecutado/manual, usar
   `gh release edit vX.Y.Z --notes-file <arquivo>` para sincronizar as notas.
8. Validar `clonegram -v`/`clonegram --version`, `status --json` (`version`), `CloneGram vX.Y.Z`
   no TUI e `"version": "X.Y.Z"` no backup.

## Regra permanente

**A cada release/bump, atualizar a release** (notas, tag e artefatos/imagem)
antes de considerar o release concluído.
