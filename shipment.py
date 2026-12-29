# The COPYRIGHT file at the top level of this repository contains the full
# copyright notices and license terms.
from trytond.pool import PoolMeta, Pool
from trytond.model import fields, ModelSQL, ModelView
from trytond.rpc import RPC
from trytond.pyson import Bool, Eval, If
from trytond.transaction import Transaction
from trytond.i18n import gettext
from trytond.exceptions import UserError
from trytond.model.exceptions import ValidationError


class ShipmentCatalogues(ModelSQL):
    'Shipment Internal - Stock Location Catalogue'
    __name__ = 'stock.shipment.internal-stock.location.catalogue'
    shipment = fields.Many2One('stock.shipment.internal', 'Shipment')
    catalogue = fields.Many2One('stock.location.catalogue', 'Catalogue')


class ShipmentInternalCatalogLine(ModelSQL, ModelView):
    'Lines Catalog Internal'
    __name__ = 'stock.shipment.internal.catalog_line'
    catalogue = fields.Many2One('stock.location.catalogue', 'Catalogue',
        states={
            'readonly': Eval('internal_state') != 'draft',
            })
    internal_shipment = fields.Many2One('stock.shipment.internal', 'Shipment',
        required=True, ondelete='CASCADE',
        states={
            'readonly': Eval('internal_state') != 'draft',
            })
    product = fields.Many2One('product.product', 'Product', required=True,
        states={
            'readonly': Eval('internal_state') != 'draft',
            })
    quantity = fields.Float('Quantity', required=True, digits='unit',
        states={
            'readonly': Eval('internal_state') != 'draft',
            })
    max_quantity = fields.Float('Max Quantity', required=True, readonly=True,
        digits='unit', states={
            'readonly': Eval('internal_state') != 'draft',
            })
    served_quantity = fields.Function(fields.Float('Served Quantity',
        readonly=True, digits='unit'), 'on_change_with_served_quantity')
    unit = fields.Function(fields.Many2One('product.uom', 'Unit'),
        'on_change_with_unit')
    internal_state = fields.Function(fields.Selection([], 'Internal Shipment State'),
        'on_change_with_internal_state')
    moves = fields.One2Many('stock.move', 'origin', 'Moves', readonly=True)
    move_state = fields.Function(fields.Selection('get_move_states', 'Move State'),
        'get_move_state')
    move_state_string = move_state.translated('move_state')

    @classmethod
    def __setup__(cls):
        Internal = Pool().get('stock.shipment.internal')
        super(ShipmentInternalCatalogLine, cls).__setup__()
        cls.internal_state.selection = Internal.state.selection

    @staticmethod
    def default_quantity():
        return 0

    @staticmethod
    def get_move_states():
        Move = Pool().get('stock.move')
        return [(None, '')] + Move.state.selection

    @classmethod
    def get_move_state(cls, lines, name):
        res = dict((x.id, None) for x in lines)
        for line in lines:
            moves = line.moves
            if not moves:
                continue

            if len(moves) > 1:
                moves_states = [m.state for m in moves if m.state != 'cancel']
                move_state = moves_states[0] if moves_states else 'cancel'
            else:
                move_state = moves[0].state
            res[line.id] = move_state
        return res

    @fields.depends('internal_shipment', '_parent_internal_shipment.moves')
    def on_change_with_served_quantity(self, name=None):
        if not self.internal_shipment:
            return 0
        for move in self.internal_shipment.moves:
            if move.product == self.product:
                return int(move.quantity)
        return 0

    @fields.depends('product')
    def on_change_with_unit(self, name=None):
        if self.product:
            return self.product.default_uom.id

    @fields.depends('internal_shipment', '_parent_internal_shipment.state')
    def on_change_with_internal_state(self, name=None):
        if self.internal_shipment:
            return self.internal_shipment.state

    @classmethod
    def validate(cls, lines):
        for line in lines:
            line.check_validate_max_quantity()

    def check_validate_max_quantity(self):
        if self.quantity > self.max_quantity:
            raise ValidationError(gettext('intern_catalogue.msg_error_quantity_product',
                    product=self.product.rec_name,
                    amount=self.max_quantity))

    def get_rec_name(self, name):
        parts = []
        if self.product:
            parts.append(self.product.rec_name)
        if self.quantity is not None:
            parts.append(str(self.quantity))
        return ' — '.join(parts) or super().get_rec_name(name)

    @classmethod
    def search_rec_name(cls, name, clause):
        return [('product.rec_name', *clause[1:])]


class ShipmentInternal(metaclass=PoolMeta):
    __name__ = 'stock.shipment.internal'
    employee = fields.Many2One('company.employee', 'Employee',
        states={
            'readonly': Eval('state').in_(['cancel', 'done']),
        }, help='Employee that made the request')
    catalogues = fields.Many2Many(
        'stock.shipment.internal-stock.location.catalogue',
        'shipment', 'catalogue', 'Catalogues',
        domain=[
            If(Eval('state').in_(['draft', 'waiting']), ('location', '=', Eval('from_location')), ())
        ], states={
            'readonly': Eval('state').in_(['cancel', 'done']),
            })
    catalog_lines = fields.One2Many('stock.shipment.internal.catalog_line',
        'internal_shipment', 'Catalog Lines', readonly=True,
        states={
            'readonly': Eval('state').in_(['cancel', 'done']),
            }, help='Lines entered by the user')

    @classmethod
    def __setup__(cls):
        super(ShipmentInternal, cls).__setup__()
        cls.__rpc__.update({
            'app_create_lines': RPC(readonly=False),
            'app_create_moves': RPC(readonly=False),
            })
        cls._buttons.update({
            'create_lines': {
                'invisible': Bool(Eval('catalog_lines')),
                },
            'create_moves': {
                'invisible': (~Bool(Eval('catalog_lines')) |
                    (Eval('state') != 'draft')),
                },
            })

    @classmethod
    def default_to_location(cls):
        return Transaction().context.get('catalogue_to_location')

    @classmethod
    def app_create_lines(cls, shipment_ids):
        shipments = cls.browse(shipment_ids)
        cls.create_lines(shipments)

    @classmethod
    @ModelView.button
    def create_lines(cls, shipments):
        CatalogLine = Pool().get('stock.shipment.internal.catalog_line')

        to_create = []
        for shipment in shipments:
            for catalogue in shipment.catalogues:
                for catalog_line in catalogue.lines:
                    new_line = CatalogLine()
                    new_line.internal_shipment = shipment
                    new_line.product = catalog_line.product
                    new_line.max_quantity = catalog_line.max_quantity
                    new_line.catalogue = catalogue
                    to_create.append(new_line)
        if to_create:
            CatalogLine.create([x._save_values() for x in to_create])

    @classmethod
    def app_create_moves(cls, shipment_ids):
        shipments = cls.browse(shipment_ids)
        cls.create_moves(shipments)

    @classmethod
    @ModelView.button
    def create_moves(cls, shipments):
        pool = Pool()
        Move = pool.get('stock.move')
        CatalogLine = pool.get('stock.shipment.internal.catalog_line')

        to_create = []
        to_delete = []
        same_from_to_locations = set()
        for shipment in shipments:
            if shipment.state != 'draft' or not shipment.catalog_lines:
                continue
            to_delete += [m for m in shipment.moves
                    if (m.state in ('draft', 'cancel')
                    and (m.origin
                        and getattr(m.origin, '__name__', None) == CatalogLine.__name__))]
            move_lines_with_quantity = [line for line in shipment.catalog_lines
                if line.quantity > 0]
            for line in move_lines_with_quantity:
                move = Move()
                move.shipment = shipment
                move.company = shipment.company
                move.from_location = line.catalogue.location
                move.to_location = shipment.to_location
                if move.from_location == move.to_location:
                    same_from_to_locations.add(move.from_location.rec_name)
                    break
                move.product = line.product
                move.on_change_product()
                move.quantity = line.quantity
                move.origin = line
                to_create.append(move)
        if same_from_to_locations:
            raise UserError(gettext('intern_catalogue.msg_same_from_to_locations',
                    locations=','.join(list(same_from_to_locations))))

        if to_delete:
            Move.draft(to_delete)
            Move.delete(to_delete)

        if to_create:
            Move.create([x._save_values() for x in to_create])

    @classmethod
    def draft(cls, shipments):
        pool = Pool()
        CatalogLine = pool.get('stock.shipment.internal.catalog_line')
        Move = pool.get('stock.move')

        # remove all moves to_location is transit and origin is from catalogue lines
        to_delete = []
        for shipment in shipments:
            for m in shipment.moves:
                if (m.to_location == shipment.transit_location and m.origin
                        and isinstance(m.origin.origin, CatalogLine)):
                    to_delete.append(m)
        if to_delete:
            Move.delete(to_delete)

        super(ShipmentInternal, cls).draft(shipments)

        # remove and create new moves from catalog lines
        shipments = [s for s in shipments if s.catalog_lines]
        if shipments:
            cls.create_moves(shipments)


class Move(metaclass=PoolMeta):
    __name__ = 'stock.move'

    @classmethod
    def _get_origin(cls):
        models = super(Move, cls)._get_origin()
        models.append('stock.shipment.internal.catalog_line')
        return models
