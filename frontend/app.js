// Helpers compartilhados pelas páginas. A API é servida na mesma origem
// (as páginas vêm de /frontend/ do próprio FastAPI), por isso os caminhos são absolutos.

const NO_NAVEGADOR = typeof window !== 'undefined';

function lerSessao() {
    try { return JSON.parse(localStorage.getItem('sessao') || 'null'); } catch { return null; }
}

const sessao = NO_NAVEGADOR ? lerSessao() : null;

async function api(caminho, opcoes = {}) {
    const headers = { 'Content-Type': 'application/json', ...(opcoes.headers || {}) };
    if (sessao?.token) headers['Authorization'] = `Bearer ${sessao.token}`;

    let resp;
    try {
        resp = await fetch(caminho, { ...opcoes, headers });
    } catch {
        throw new Error('Sem conexão com o servidor. Confira sua internet e tente de novo.');
    }
    const corpo = await resp.json().catch(() => null);

    // 401 numa rota privada = sessão vencida. No /login, 401 é só senha errada: não redireciona.
    if (resp.status === 401 && headers['Authorization']) {
        localStorage.removeItem('sessao');
        window.location.href = 'login.html?sessao=expirada';
        throw new Error('Sua sessão terminou. Entre de novo.');
    }
    if (!resp.ok) {
        const detalhe = typeof corpo?.detail === 'string' ? corpo.detail : null;
        const erro = new Error(detalhe || `Algo deu errado do nosso lado (erro ${resp.status}). Tente de novo em instantes.`);
        erro.status = resp.status;
        throw erro;
    }
    return corpo;
}

function exigirSessao() {
    if (!sessao) window.location.replace('login.html');
    return sessao;
}

async function sair() {
    try { await api('/logout', { method: 'POST' }); } catch { /* sai mesmo sem resposta */ }
    localStorage.removeItem('sessao');
    window.location.href = 'login.html?saiu=1';
}

// ---------- Elementos ----------

function el(tag, atributos = {}, ...filhos) {
    const no = document.createElement(tag);
    for (const [chave, valor] of Object.entries(atributos)) {
        if (valor == null || valor === false) continue;
        if (chave === 'class') no.className = valor;
        else if (chave.startsWith('on')) no.addEventListener(chave.slice(2), valor);
        else no.setAttribute(chave, valor === true ? '' : valor);
    }
    no.append(...filhos.flat().filter(f => f != null && f !== false));
    return no;
}

// Mostra um aviso num contêiner e leva o foco até ele (leitor de tela lê na hora).
function mostrarAviso(contêiner, tipo, titulo, texto, ...extras) {
    contêiner.textContent = '';
    if (!tipo) return;
    const aviso = el('div', { class: `aviso ${tipo}`, role: tipo === 'erro' ? 'alert' : 'status', tabindex: '-1' },
        titulo && el('strong', {}, titulo),
        texto && el('p', {}, texto),
        ...extras);
    contêiner.appendChild(aviso);
    aviso.focus({ preventScroll: false });
    return aviso;
}

// Botão em estado de espera: continua focável (aria-disabled), anuncia o novo rótulo.
async function comBotao(botao, textoCarregando, acao) {
    if (botao.getAttribute('aria-disabled') === 'true') return;
    const original = botao.textContent;
    botao.setAttribute('aria-disabled', 'true');
    botao.classList.add('carregando');
    botao.textContent = textoCarregando;
    try {
        return await acao();
    } finally {
        botao.removeAttribute('aria-disabled');
        botao.classList.remove('carregando');
        botao.textContent = original;
    }
}

// ---------- Formulários ----------

const EMAIL_VALIDO = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;
const SENHA_MINIMO = 8;

const regras = {
    nome: (v) => !v.trim() ? 'Informe seu nome.' : null,
    email: (v) => !v.trim() ? 'Informe seu e-mail.'
        : !EMAIL_VALIDO.test(v.trim()) ? 'Confira o e-mail. Ele precisa ter o formato nome@exemplo.com.' : null,
    senhaAtual: (v) => !v ? 'Informe sua senha.' : null,
    senhaNova: (v) => !v ? 'Crie uma senha.'
        : v.length < SENHA_MINIMO ? `A senha precisa ter pelo menos ${SENHA_MINIMO} caracteres. Faltam ${SENHA_MINIMO - v.length}.` : null,
};

function _erroDoCampo(campo) {
    const id = `${campo.id}-erro`;
    let erro = document.getElementById(id);
    if (!erro) {
        erro = el('p', { class: 'erro-campo', id });
        const ancora = campo.tagName === 'FIELDSET'
            ? campo.querySelector('.opcoes')
            : (campo.closest('.senha') || campo);
        ancora.insertAdjacentElement('afterend', erro);
    }
    return erro;
}

function marcarErro(campo, mensagem) {
    const alvo = campo;
    const descritos = (alvo.getAttribute('aria-describedby') || '').split(' ').filter(Boolean);
    const idErro = `${campo.id}-erro`;
    if (mensagem) {
        _erroDoCampo(campo).textContent = mensagem;
        alvo.setAttribute('aria-invalid', 'true');
        if (!descritos.includes(idErro)) alvo.setAttribute('aria-describedby', [idErro, ...descritos].join(' '));
    } else {
        document.getElementById(idErro)?.remove();
        alvo.removeAttribute('aria-invalid');
        alvo.setAttribute('aria-describedby', descritos.filter(d => d !== idErro).join(' '));
        if (!alvo.getAttribute('aria-describedby')) alvo.removeAttribute('aria-describedby');
    }
}

// Valida ao enviar e, depois da primeira tentativa, a cada digitação nos campos com erro
// ("avisa tarde, perdoa cedo"): ninguém leva bronca antes de terminar de digitar.
function prepararFormulario(form, { validacoes, resumo, aoEnviar }) {
    let tentou = false;

    const validar = () => validacoes
        .map(([campo, regra]) => {
            const msg = regra(campo.value ?? '', campo);
            marcarErro(campo, msg);
            return msg ? { campo, msg } : null;
        })
        .filter(Boolean);

    for (const [campo, regra] of validacoes) {
        const evento = campo.tagName === 'FIELDSET' ? 'change' : 'input';
        campo.addEventListener(evento, () => {
            if (tentou && campo.getAttribute('aria-invalid') === 'true') marcarErro(campo, regra(campo.value ?? '', campo));
        });
    }

    form.addEventListener('submit', async (e) => {
        e.preventDefault();
        tentou = true;
        const erros = validar();
        resumo.textContent = '';

        if (erros.length) {
            if (erros.length === 1) {
                erros[0].campo.focus();
                return;
            }
            const caixa = el('div', { class: 'resumo-erros', role: 'alert', tabindex: '-1' },
                el('h2', {}, `Corrija ${erros.length} campos para continuar`),
                el('ul', {}, erros.map(({ campo, msg }) => el('li', {}, el('a', {
                    href: `#${campo.id}`,
                    onclick: (ev) => { ev.preventDefault(); (campo.querySelector?.('input') || campo).focus(); },
                }, msg)))));
            resumo.appendChild(caixa);
            caixa.focus();
            return;
        }

        const botao = form.querySelector('[type="submit"]');
        try {
            await comBotao(botao, botao.dataset.carregando || 'Enviando…', aoEnviar);
        } catch (erro) {
            mostrarAviso(resumo, 'erro', null, erro.message);
        }
    });
}

// Campo de senha: botão mostrar/ocultar e aviso de Caps Lock.
function prepararSenha(campo) {
    const botao = campo.closest('.senha')?.querySelector('.alternar');
    if (botao) {
        botao.addEventListener('click', () => {
            const mostrar = campo.type === 'password';
            campo.type = mostrar ? 'text' : 'password';
            // Rótulo acessível contém o texto visível (WCAG 2.5.3) e diz o que o botão fará.
            botao.textContent = mostrar ? 'Ocultar' : 'Mostrar';
            botao.setAttribute('aria-label', mostrar ? 'Ocultar senha' : 'Mostrar senha');
            campo.focus();
        });
    }
    const caps = document.getElementById(`${campo.id}-caps`);
    if (caps) {
        const conferir = (e) => { if (e.getModifierState) caps.hidden = !e.getModifierState('CapsLock'); };
        campo.addEventListener('keydown', conferir);
        campo.addEventListener('keyup', conferir);
        campo.addEventListener('blur', () => { caps.hidden = true; });
    }
    const regra = document.getElementById(`${campo.id}-regra`);
    if (regra) {
        const atualizar = () => {
            const faltam = SENHA_MINIMO - campo.value.length;
            regra.classList.toggle('cumprida', faltam <= 0);
            regra.textContent = faltam <= 0
                ? `Tamanho ok (${campo.value.length} caracteres).`
                : campo.value.length
                    ? `Use pelo menos ${SENHA_MINIMO} caracteres. Faltam ${faltam}.`
                    : `Use pelo menos ${SENHA_MINIMO} caracteres. Uma frase curta é fácil de lembrar e difícil de adivinhar.`;
        };
        campo.addEventListener('input', atualizar);
        atualizar();
    }
}

// ---------- Editor de palavras-chave (cadastro e painel) ----------

const SUGESTOES = ['Educação', 'Saúde', 'Enfermagem', 'Direito', 'Computação', 'Engenharia',
    'Agronomia', 'Biologia', 'Letras', 'História', 'Administração', 'Psicologia'];

function normalizar(p) { return p.trim().replace(/\s+/g, ' '); }

function criarEditorInteresses(raiz, { inicial = [], aoMudar = () => {} } = {}) {
    let lista = [...inicial];
    const campo = raiz.querySelector('input');
    const lista_ul = raiz.querySelector('.etiquetas');
    const anuncio = raiz.querySelector('.anuncio');
    const sugestoes = raiz.querySelector('.sugestoes ul');

    const anunciar = (texto) => { if (anuncio) { anuncio.textContent = ''; setTimeout(() => { anuncio.textContent = texto; }, 30); } };
    const contar = () => lista.length === 1 ? '1 palavra-chave' : `${lista.length} palavras-chave`;

    function desenhar(focarIndice) {
        lista_ul.textContent = '';
        lista.forEach((palavra, i) => {
            lista_ul.appendChild(el('li', {},
                el('span', {}, palavra),
                el('button', { type: 'button', 'aria-label': `Remover ${palavra}`, title: `Remover ${palavra}`,
                    onclick: () => remover(i) }, '×')));
        });
        if (sugestoes) {
            sugestoes.textContent = '';
            SUGESTOES.filter(s => !tem(s)).slice(0, 8).forEach(s => sugestoes.appendChild(
                el('li', {}, el('button', { type: 'button', onclick: () => adicionar([s], true) }, s))));
            sugestoes.closest('.sugestoes').hidden = !sugestoes.children.length;
        }
        if (focarIndice != null) {
            const botoes = lista_ul.querySelectorAll('button');
            (botoes[Math.min(focarIndice, botoes.length - 1)] || campo).focus();
        }
    }

    const tem = (p) => lista.some(x => x.toLowerCase() === p.toLowerCase());

    function adicionar(palavras, daSugestao = false) {
        const novas = [];
        for (const bruta of palavras) {
            const p = normalizar(bruta).slice(0, 100);
            if (p && !tem(p)) { lista.push(p); novas.push(p); }
        }
        if (!novas.length) {
            if (palavras.some(p => normalizar(p))) anunciar('Essa palavra-chave já está na lista.');
            return;
        }
        desenhar();
        anunciar(`${novas.join(', ')} adicionada${novas.length > 1 ? 's' : ''}. ${contar()}.`);
        if (daSugestao) campo.focus();
        aoMudar(lista, { tipo: 'adicionou', palavras: novas });
    }

    function remover(i) {
        const [removida] = lista.splice(i, 1);
        desenhar(i);
        anunciar(`${removida} removida. ${contar()}.`);
        aoMudar(lista, { tipo: 'removeu', palavras: [removida], indice: i });
    }

    function enviarCampo() {
        const partes = campo.value.split(',');
        campo.value = '';
        adicionar(partes);
    }

    campo.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') { e.preventDefault(); enviarCampo(); }
        if (e.key === ',') { e.preventDefault(); enviarCampo(); }
    });
    raiz.querySelector('.adicionar button')?.addEventListener('click', enviarCampo);

    desenhar();
    return {
        get lista() { return [...lista]; },
        pendente: () => campo.value,
        definir(nova) { lista = [...nova]; desenhar(); },
        restaurar(palavra, indice) { lista.splice(indice, 0, palavra); desenhar(); aoMudar(lista, { tipo: 'desfez', palavras: [palavra] }); },
        enviarCampo,
    };
}

// ---------- Datas e editais ----------

function hojePorExtenso(data = new Date()) {
    const texto = data.toLocaleDateString('pt-BR', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });
    return texto.charAt(0).toUpperCase() + texto.slice(1);
}

function dataCurta(iso) {
    if (!iso) return null;
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? null : d.toLocaleDateString('pt-BR', { day: 'numeric', month: 'short' }).replace('.', '');
}

function iniciais(nome) {
    const partes = String(nome || '').trim().split(/\s+/).filter(Boolean);
    if (!partes.length) return '?';
    return (partes[0][0] + (partes.length > 1 ? partes[partes.length - 1][0] : '')).toUpperCase();
}

function paraData(texto) {
    const achado = /(\d{2})\/(\d{2})\/(\d{4})/.exec(texto || '');
    if (!achado) return null;
    const [, dia, mes, ano] = achado;
    const data = new Date(Number(ano), Number(mes) - 1, Number(dia));
    return Number.isNaN(data.getTime()) ? null : data;
}

// O scraper grava o resumo como "[UFPA] Contém: computação" e o motor do SIGAA põe o
// período no título. Aqui isso vira etiqueta de instituição e de prazo.
function interpretarEdital(edital, hoje = new Date()) {
    const resumo = edital.resumo || '';
    const casouResumo = /^\[([^\]]+)\]\s*Contém:\s*(.+)$/i.exec(resumo);

    let titulo = edital.titulo || '(sem título)';
    let prazo = null;

    const casouPrazo = /\s*\(inscrições:\s*([^)]+)\)\s*$/i.exec(titulo);
    if (casouPrazo) {
        titulo = titulo.slice(0, casouPrazo.index).trim();
        const periodo = casouPrazo[1].trim();
        const fim = paraData(periodo.split(/\ba\b/).pop());
        prazo = { rotulo: `inscrições: ${periodo}`, urge: false };

        if (fim) {
            const zerar = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
            const dias = Math.round((zerar(fim) - zerar(hoje)) / 86400000);
            if (dias < 0) prazo = { rotulo: 'inscrições encerradas', urge: false };
            else if (dias === 0) prazo = { rotulo: 'último dia de inscrição', urge: true };
            else prazo = { rotulo: `encerra em ${dias} dia${dias > 1 ? 's' : ''}`, urge: dias <= 7 };
        }
    }

    return {
        titulo,
        prazo,
        instituicao: casouResumo ? casouResumo[1] : null,
        palavra: casouResumo ? casouResumo[2] : (resumo || null),
    };
}

// Portais publicam muitos títulos TODO EM MAIÚSCULAS, que cansam a leitura. Não reescrevemos
// o texto (perderia siglas e nomes próprios): a página só troca o desenho para versalete.
function emCaixaAlta(texto) {
    const letras = (texto || '').replace(/[^A-Za-zÀ-ÿ]/g, '');
    if (letras.length < 12) return false;
    const maiusculas = letras.replace(/[^A-ZÀ-Þ]/g, '').length;
    return maiusculas / letras.length > 0.7;
}

// Links vêm de sites externos: só deixa passar http(s).
function linkSeguro(url) {
    try {
        const base = NO_NAVEGADOR ? window.location.origin : 'https://x';
        const parsed = new URL(url, base);
        return ['http:', 'https:'].includes(parsed.protocol) ? parsed.href : null;
    } catch {
        return null;
    }
}

// Preenche os elementos com data-hoje e data-ano em qualquer página.
if (NO_NAVEGADOR) {
    document.addEventListener('DOMContentLoaded', () => {
        document.querySelectorAll('[data-hoje]').forEach(n => { n.textContent = hojePorExtenso(); });
    });
}

if (typeof module !== 'undefined') {
    module.exports = { interpretarEdital, iniciais, linkSeguro, paraData, regras, normalizar, emCaixaAlta };
}
