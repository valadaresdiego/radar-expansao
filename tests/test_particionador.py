import pytest

from src.ingestao.particionador import (
    ESCOPO_MACRO,
    ESCOPO_MUNICIPAL,
    Particao,
    agrupar_periodos,
    bissectar,
    localidades_mesorregiao,
    planejar_particoes,
)

MG = 853

# Códigos usados só como dado de teste (a fonte real é silver.dim_indicador).
AGREGADOS_MUNICIPAIS = {6579: 9324, 4709: 93, 5938: 37}
AGREGADO_IPCA = 7060
VARIAVEIS_IPCA = (63, 2265)

# Contagem aproximada de municípios por UF (código IBGE da UF).
MUNICIPIOS_POR_UF = {
    11: 52, 12: 22, 13: 62, 14: 15, 15: 144, 16: 16, 17: 139,
    21: 217, 22: 224, 23: 184, 24: 167, 25: 223, 26: 185, 27: 102, 28: 75, 29: 417,
    31: 853, 32: 78, 33: 92, 35: 645,
    41: 399, 42: 295, 43: 497,
    50: 79, 51: 142, 52: 246, 53: 1,
}
PERIODOS_6579 = [str(a) for a in [*range(2001, 2007), 2008, 2009, *range(2011, 2022), 2024, 2025, 2026]]
PERIODOS_5938 = [str(a) for a in range(2002, 2024)]
PERIODOS_4709 = ["2022"]
MESES_IPCA = [f"{a}{m:02d}" for a in range(2020, 2027) for m in range(1, 13)][:82]


def periodos(n):
    return [str(2000 + i) for i in range(n)]


def test_fixtures_sinteticas_tem_tamanhos_esperados():
    assert len(MUNICIPIOS_POR_UF) == 27
    assert len(PERIODOS_6579) == 22
    assert len(PERIODOS_5938) == 22
    assert len(MESES_IPCA) == 82


@pytest.mark.parametrize("n_periodos, n_grupos", [(22, 1), (23, 1), (24, 2)])
def test_mg_agrupa_periodos(n_periodos, n_grupos):
    grupos = agrupar_periodos(periodos(n_periodos), MG, 20000)
    assert len(grupos) == n_grupos
    assert all(MG * len(g) <= 20000 for g in grupos)
    assert [p for g in grupos for p in g] == periodos(n_periodos)


def test_grupos_contiguos_e_ordenados():
    grupos = agrupar_periodos(periodos(24), MG, 20000)
    assert [len(g) for g in grupos] == [23, 1]


def test_municipios_acima_do_limite_um_periodo_por_grupo():
    grupos = agrupar_periodos(periodos(3), 30000, 20000)
    assert grupos == [["2000"], ["2001"], ["2002"]]


def test_agrupar_periodos_vazio():
    assert agrupar_periodos([], MG, 20000) == []


def test_limite_e_parametro():
    assert len(agrupar_periodos(periodos(10), 100, 500)) == 2


def test_bissectar_par():
    assert bissectar(["a", "b", "c", "d"]) == (["a", "b"], ["c", "d"])


def test_bissectar_impar():
    esq, dir_ = bissectar(["a", "b", "c", "d", "e"])
    assert (esq, dir_) == (["a", "b"], ["c", "d", "e"])
    assert esq + dir_ == ["a", "b", "c", "d", "e"]


def test_bissectar_dois_elementos():
    assert bissectar(["a", "b"]) == (["a"], ["b"])


def test_bissectar_um_elemento_nao_e_bissectavel():
    assert bissectar(["2024"]) is None


def test_bissectar_vazio_levanta():
    with pytest.raises(ValueError):
        bissectar([])


def test_localidades_mesorregiao():
    assert localidades_mesorregiao(3101) == "N6[N7[3101]]"


def test_particao_municipal_formato():
    p = planejar_particoes(
        6579, 9324, {31: MG}, ["2024", "2025", "2026"], escopo=ESCOPO_MUNICIPAL
    )
    assert p == [Particao(6579, 9324, "N6[N3[31]]", 31, "2024|2025|2026")]


def test_ipca_uma_particao_por_variavel():
    for variavel in VARIAVEIS_IPCA:
        p = planejar_particoes(
            AGREGADO_IPCA, variavel, MUNICIPIOS_POR_UF, MESES_IPCA, escopo=ESCOPO_MACRO
        )
        assert len(p) == 1
        assert p[0].localidades == "N1[all]"
        assert p[0].uf_id is None
        assert p[0].periodos.split("|") == MESES_IPCA


def test_macro_propaga_a_classificacao():
    p = planejar_particoes(
        7060, 63, {}, MESES_IPCA, escopo=ESCOPO_MACRO, classificacao="315[7169]"
    )
    assert [x.classificacao for x in p] == ["315[7169]"]


def test_classificacao_default_none():
    assert Particao(1, 2, "N1[all]", None, "2024").classificacao is None
    p = planejar_particoes(7060, 63, {}, MESES_IPCA, escopo=ESCOPO_MACRO)
    assert p[0].classificacao is None


def test_municipal_ignora_a_classificacao():
    p = planejar_particoes(
        6579, 9324, {31: MG}, ["2024"], escopo=ESCOPO_MUNICIPAL, classificacao="315[7169]"
    )
    assert p[0].classificacao is None


def test_escopo_invalido_levanta():
    with pytest.raises(ValueError):
        planejar_particoes(6579, 9324, MUNICIPIOS_POR_UF, ["2024"], escopo="regional")


def test_escopo_macro_ignora_municipios_por_uf():
    com_ufs = planejar_particoes(7060, 63, MUNICIPIOS_POR_UF, MESES_IPCA, escopo=ESCOPO_MACRO)
    sem_ufs = planejar_particoes(7060, 63, {}, MESES_IPCA, escopo=ESCOPO_MACRO)
    assert com_ufs == sem_ufs
    assert len(com_ufs) == 1


def test_mesorregiao_id_default_none():
    assert Particao(1, 2, "N1[all]", None, "2024").mesorregiao_id is None
    p = planejar_particoes(6579, 9324, {31: MG}, ["2024"], escopo=ESCOPO_MUNICIPAL)
    assert p[0].mesorregiao_id is None


def test_carga_completa_83_particoes_dentro_do_limite():
    limite = 20000
    particoes = []
    por_agregado = {6579: PERIODOS_6579, 4709: PERIODOS_4709, 5938: PERIODOS_5938}
    for agregado, variavel in AGREGADOS_MUNICIPAIS.items():
        particoes += planejar_particoes(
            agregado, variavel, MUNICIPIOS_POR_UF, por_agregado[agregado], limite,
            escopo=ESCOPO_MUNICIPAL,
        )
    for variavel in VARIAVEIS_IPCA:
        particoes += planejar_particoes(
            AGREGADO_IPCA, variavel, MUNICIPIOS_POR_UF, MESES_IPCA, limite, escopo=ESCOPO_MACRO
        )
    assert len(particoes) == 27 * 3 + 2 == 83
    for p in particoes:
        if p.uf_id is not None:
            assert MUNICIPIOS_POR_UF[p.uf_id] * len(p.periodos.split("|")) <= limite
