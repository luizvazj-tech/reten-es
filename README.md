# Retenções

Sistema para consultar regras, apurar e auditar retenções sobre serviços entre pessoas jurídicas privadas.

**Estado atual:** estrutura e telas. As regras R1 a R6 estão cadastradas sem alíquota nem condição de incidência, pendentes de conferência no texto oficial, e o motor se recusa a calcular com elas. R4 está bloqueada.

## Organização

- `retencoes/dados/regras.json`: parâmetros legais, separados do código, com vigência, fundamento e situação.
- `retencoes/regras.py`: leitura e validação das regras e de suas vigências.
- `retencoes/cadastros.py`: tomador, prestador, contrato, nota e pagamento.
- `retencoes/motor.py`: apuração em aritmética decimal, com cópia da regra aplicada em cada resultado.
- `retencoes/auditoria.py`: confronto entre o que foi retido e o que foi apurado.
- `retencoes/armazenamento.py`: gravação por escritório, histórico inalterável de apurações e registro de acessos.
- `retencoes/importacao.py`: leitura da planilha de notas em CSV.
- `retencoes/web.py`, `telas/` e `estilo/`: telas de notas, importação, regras, histórico e memória de cálculo.

## Abrir o sistema

`pip install -r requirements.txt` instala o necessário. `python3 -m retencoes.administrar demonstracao` abre em http://localhost:5000 uma demonstração com dados e regras fictícios e informa a senha de entrada.

Para uso real, defina `RETENCOES_CHAVE` (ao menos 32 caracteres aleatórios) e `RETENCOES_BANCO` (caminho do banco), crie o acesso com `python3 -m retencoes.administrar criar-acesso EMAIL --novo-escritorio NOME` e sirva `retencoes.web:criar()` por um servidor WSGI atrás de HTTPS. O banco contém dados de clientes: exige disco cifrado e cópia de segurança.

## Ativar uma regra

A regra só passa a `conferida` com texto oficial, responsável e data da conferência, vigência, alíquotas, critério temporal, arredondamento e condições preenchidos. Falta de qualquer deles impede a leitura do arquivo. Mudança legal gera nova versão com nova vigência; a versão anterior permanece.

## Testes

Com as dependências instaladas: `python3 -m unittest discover -s testes -t .`

Os testes usam dados e percentuais fictícios, sem valor jurídico.
