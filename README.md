# Retenções

Sistema para consultar regras, apurar e auditar retenções sobre serviços entre pessoas jurídicas privadas.

**Estado atual:** somente a estrutura. As regras R1 a R6 estão cadastradas sem alíquota nem condição de incidência, pendentes de conferência no texto oficial, e o motor se recusa a calcular com elas. R4 está bloqueada.

## Organização

- `retencoes/dados/regras.json`: parâmetros legais, separados do código, com vigência, fundamento e situação.
- `retencoes/regras.py`: leitura e validação das regras e de suas vigências.
- `retencoes/cadastros.py`: tomador, prestador, contrato, nota e pagamento.
- `retencoes/motor.py`: apuração em aritmética decimal, com cópia da regra aplicada em cada resultado.
- `retencoes/auditoria.py`: confronto entre o que foi retido e o que foi apurado.
- `retencoes/armazenamento.py`: gravação por escritório, histórico inalterável de apurações e registro de acessos.

## Ativar uma regra

A regra só passa a `conferida` com texto oficial, responsável e data da conferência, vigência, alíquotas, critério temporal, arredondamento e condições preenchidos. Falta de qualquer deles impede a leitura do arquivo. Mudança legal gera nova versão com nova vigência; a versão anterior permanece.

## Testes

`python3 -m unittest discover -s testes -t .`

Os testes usam dados e percentuais fictícios, sem valor jurídico.
