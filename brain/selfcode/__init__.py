"""Software auto-evolutivo: o cérebro levanta uma intenção ("preciso corrigir X", "preciso de uma feature Y"),
um pipeline com um modelo de código da OpenAI analisa o repositório e propõe uma mudança validada em sandbox,
o dono aprova no painel, a mudança é aplicada com backup e o Bip reinicia — com rollback automático se não subir.

Este __init__ é propositalmente vazio: o supervisor (`brain.selfcode.supervisor`) importa só `backup`, que usa só a
biblioteca padrão, para conseguir desfazer uma mudança mesmo que ela tenha quebrado o resto do código.
"""
