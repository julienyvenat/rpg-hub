"""Routes du rôle observateur, lots 0 et 3 (contrat : docs/observers.md)."""
from uuid import UUID

from fastapi import Depends, Query, Request
from pydantic import Field

from rpg_hub.core.observers import Observers


def register_observers(app, accounts, settings, Input):
    scoped = app.state.hub_scoped
    observers = Observers(accounts, app.state.sessions, settings.origin, app.state.platform, app.state.dependencies)
    app.state.observers = observers

    class Accept(Input):
        code: str = Field(min_length=12, max_length=32)

    class Share(Input):
        open: bool

    def session_ref(ident):
        return 'session/' + str(ident)

    @app.get('/api/v1/games/{ident}/observers')
    def listing(ident: UUID, actor=Depends(scoped('hub:read'))):
        """OB-4 : l'hôte (avec les invitations en attente) et les joueurs de la partie."""
        return observers.view(actor, session_ref(ident))

    @app.post('/api/v1/games/{ident}/observers', status_code=201)
    def invite(ident: UUID, actor=Depends(scoped('hub:state', True))):
        """OB-3, OB-12 : l'hôte seul ; lien et code à usage unique, 5 observateurs au plus."""
        return observers.invite(actor, session_ref(ident))

    @app.delete('/api/v1/games/{ident}/observers/{observer}')
    def remove(ident: UUID, observer: UUID, actor=Depends(scoped('hub:state', True))):
        """OB-6 : retrait par l'hôte, à tout moment ; renvoie la liste à jour."""
        observers.remove(actor, session_ref(ident), 'observer/' + str(observer))
        return observers.view(actor, session_ref(ident))

    @app.post('/api/v1/games/{ident}/observers/{observer}/opposition')
    def oppose(ident: UUID, observer: UUID, actor=Depends(scoped('hub:state', True))):
        """OB-5 : un joueur s'oppose avant la séance ; l'opposant n'est jamais enregistré. Renvoie la liste à jour."""
        return observers.oppose(actor, session_ref(ident), 'observer/' + str(observer))

    @app.put('/api/v1/games/{ident}/observers/{observer}/summary')
    def share(ident: UUID, observer: UUID, body: Share, actor=Depends(scoped('hub:state', True))):
        """OB-11, §9 : l'hôte ouvre ou ferme le résumé de la campagne à un observateur ; renvoie la liste à jour."""
        return observers.share(actor, session_ref(ident), 'observer/' + str(observer), body.open)

    @app.post('/api/v1/observe')
    def accept(body: Accept, actor=Depends(scoped('hub:write', True))):
        """OB-7 : le compte connecté accepte l'invitation (lien ou code)."""
        return observers.accept(actor, body.code)

    @app.get('/api/v1/observing')
    def mine(actor=Depends(scoped('hub:read'))):
        return observers.mine(actor)

    @app.get('/api/v1/observing/{observer}/summary')
    def summary(observer: UUID, request: Request, actor=Depends(scoped('hub:read'))):
        """OB-11 : le résumé joueurs de la campagne, si l'hôte l'a ouvert à cet observateur admis ; 403 sinon."""
        return observers.summary(actor, 'observer/' + str(observer), request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/observer')
    def check(ident: UUID, subject: str = Query(max_length=80), actor=Depends(scoped('hub:read'))):
        """Lu par rpg-table (jeton machine) à chaque autorisation : observateur admis ou 404."""
        return observers.check(actor, session_ref(ident), subject)
